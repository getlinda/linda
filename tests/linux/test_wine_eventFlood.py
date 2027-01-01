"""The Wine bridge keeps working through a flood of events, such as an installer's progress bar sends,
and comes back when its main thread dies all the same.

A WinEvent is delivered while the bridge waits for the answer to a message of its own, so a handler that
asks the window something for every event was entered again inside itself, once for every event that came
in meanwhile, until its stack was full. The bridge then stayed as a half-dead process and every Windows
program was silent.

	LINDA_RIG_WM=marco nix develop . -c tests/linux/rig python3 -m pytest -q tests/linux/test_wine_eventFlood.py
"""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from wineRig import (
	WINE_ENV_DEFAULTS,
	_browseSession,
	_compileFixture,
	_DirectWineBridge,
	wineBrowseBuild,  # noqa: F401 (the fixtures are found by their names)
	wineBrowsePrefix,  # noqa: F401
)

FLOOD_C = r"""
#include <windows.h>
#include <commctrl.h>

static HWND g_bar;
static volatile LONG g_stop;

/* An installer at work: its window answers now and then, and its progress bar changes all the time. */
static DWORD WINAPI flood(LPVOID arg) {
	(void)arg;
	while (!g_stop) {
		for (int i = 0; i < 20; ++i) {
			NotifyWinEvent(EVENT_OBJECT_VALUECHANGE, g_bar, OBJID_CLIENT, CHILDID_SELF);
		}
		Sleep(1);
	}
	return 0;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, LPWSTR cmd, int show) {
	(void)prev;
	(void)cmd;
	(void)show;
	INITCOMMONCONTROLSEX icc = {sizeof(icc), ICC_PROGRESS_CLASS};
	InitCommonControlsEx(&icc);
	HWND win = CreateWindowExA(0, "#32770", "Flood Setup", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 40, 40, 420, 200,
		NULL, NULL, inst, NULL);
	g_bar = CreateWindowExA(0, PROGRESS_CLASSA, "", WS_CHILD | WS_VISIBLE, 10, 10, 380, 24, win, NULL, inst, NULL);
	HWND done = CreateWindowExA(0, "BUTTON", "Finish", WS_CHILD | WS_VISIBLE | WS_TABSTOP, 10, 60, 100, 30, win,
		NULL, inst, NULL);
	SetForegroundWindow(win);
	HANDLE thread = CreateThread(NULL, 0, flood, NULL, 0, NULL);
	DWORD began = GetTickCount();
	MSG msg;
	while (GetTickCount() - began < 6000) {
		while (PeekMessageA(&msg, NULL, 0, 0, PM_REMOVE)) {
			TranslateMessage(&msg);
			DispatchMessageA(&msg);
		}
		SendMessageA(g_bar, PBM_SETPOS, (GetTickCount() - began) / 60, 0);
		Sleep(25);
	}
	g_stop = 1;
	WaitForSingleObject(thread, 2000);
	/* The install is done, and the keyboard goes to the next button. */
	SetWindowTextA(win, "Flood Finished");
	SetFocus(done);
	while (GetMessageA(&msg, NULL, 0, 0) > 0) {
		TranslateMessage(&msg);
		DispatchMessageA(&msg);
	}
	return 0;
}
"""


# Ends the bridge's main thread and nothing else, as Wine does with a thread whose stack overflows.
END_MAIN_THREAD_C = r"""
#include <windows.h>

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, LPWSTR cmd, int show) {
	(void)inst;
	(void)prev;
	(void)cmd;
	(void)show;
	HWND sink = FindWindowW(L"LindaWineBridgeSink", NULL);
	DWORD tid = sink ? GetWindowThreadProcessId(sink, NULL) : 0;
	HANDLE thread = tid ? OpenThread(THREAD_TERMINATE, FALSE, tid) : NULL;
	return thread && TerminateThread(thread, 1) ? 0 : 1;
}
"""


@pytest.fixture(scope="module", params=["x64", "x86"])
def floodExe(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
	directory = tmp_path_factory.mktemp(f"flood-{request.param}")
	return _compileFixture(
		FLOOD_C,
		directory / f"flood_{request.param}.exe",
		request.param,
		cpp=False,
		extraLibs=["-luser32", "-lcomctl32", "-mwindows"],
	)


@pytest.fixture
def bridge(
	tmp_path: Path,
	wineBrowsePrefix: Path,  # noqa: F811
	wineBrowseBuild: Path,  # noqa: F811
) -> Iterator[_DirectWineBridge]:
	with _browseSession(tmp_path / "desktop"):
		direct = _DirectWineBridge(tmp_path, wineBrowsePrefix, wineBrowseBuild)
		try:
			yield direct
		finally:
			direct.close()


def _focusNames(bridge: _DirectWineBridge) -> list[str]:
	return [
		str((event.get("snapshot") or event).get("name"))
		for event in bridge.a11yEvents
		if event.get("kind") != "valueChange"
	]


def test_bridgeSurvivesProgressFlood(bridge: _DirectWineBridge, floodExe: Path) -> None:
	session = bridge.waitSession()
	bridge.spawn(floodExe)
	bridge.pumpUntil(lambda: any(e.get("kind") == "valueChange" for e in bridge.a11yEvents))
	# It goes on answering in the middle of it.
	until = time.monotonic() + 4
	slowest = 0.0
	while time.monotonic() < until:
		asked = time.monotonic()
		assert session.call("a11y.getFocused", {}, timeout=5.0) is not None
		slowest = max(slowest, time.monotonic() - asked)
		bridge.srv.pumpAll()
		time.sleep(0.1)
	assert slowest < 2.0, f"the bridge took {slowest:.1f} s to answer"
	# And what comes after it is still told.
	bridge.pumpUntil(lambda: "Finish" in _focusNames(bridge), timeout=20)
	assert bridge.srv.getSessions() == [session]


@pytest.fixture(scope="module")
def endMainThreadExe(tmp_path_factory: pytest.TempPathFactory) -> Path:
	directory = tmp_path_factory.mktemp("end-main-thread")
	return _compileFixture(END_MAIN_THREAD_C, directory / "end_main_thread.exe", "x64", cpp=False)


def test_bridgeWithoutMainThreadEnds(bridge: _DirectWineBridge, endMainThreadExe: Path) -> None:
	"""Linda starts a bridge again when its process has ended, so a broken one must not stay."""
	bridge.waitSession()
	proc = bridge._procs[0]
	assert bridge.spawn(endMainThreadExe).wait(20) == 0
	assert proc.wait(10) == 70


def test_serviceStartsCrashedBridgeAgain(
	bridge: _DirectWineBridge,
	wineBrowseBuild: Path,  # noqa: F811
	endMainThreadExe: Path,
) -> None:
	env = {
		**os.environ,
		**WINE_ENV_DEFAULTS,
		"WINEPREFIX": str(bridge.prefix),
	}

	def wine(*args: str) -> int:
		return subprocess.run(
			["wine", *args], env=env, capture_output=True, timeout=40, check=False
		).returncode

	exe = str(wineBrowseBuild / "bin" / "linda_wine_bridge64.exe").replace("/", "\\")
	# A service doesn't get the environment; it looks for Linda's address in the prefix.
	from linuxPlatform.wine import setup as wineSetup

	assert wineSetup.mirrorBridgeInfoToPrefix(bridge.prefix, bridge.infoFile)
	assert wine("sc", "create", "LindaWineBridge", "binPath=", f'"Z:{exe}" --service') == 0
	try:
		assert wine("net", "start", "LindaWineBridge") == 0
		seen = [bridge.pumpUntil(lambda: bridge.srv.getSessions(), timeout=20)[0]]
		for _ in range(2):
			assert bridge.spawn(endMainThreadExe).wait(20) == 0
			new = bridge.pumpUntil(
				lambda: [s for s in bridge.srv.getSessions() if s not in seen],
				timeout=20,
			)[0]
			assert new.call("a11y.getFocused", {}, timeout=5.0) is not None
			bridge.pumpUntil(lambda: not set(seen) & set(bridge.srv.getSessions()))
			seen.append(new)
	finally:
		wine("net", "stop", "LindaWineBridge")
		wine("sc", "delete", "LindaWineBridge")
