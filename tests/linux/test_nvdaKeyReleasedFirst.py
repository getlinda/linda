"""A key NVDA kept under the NVDA key stays NVDA's to its release, even when the NVDA key goes up first.

The X server ends a passive grab as the key that made it active goes up: with only that, the release of
a key NVDA took under it, let go of a moment after the NVDA key, reached the application alone, a
release of a press it never had. A video player acts on the release of Space, so NVDA+Space paused a
video now and then, whenever the NVDA key happened to go up first. Run under the rig:

	nix develop . -c tests/linux/rig python3 -m pytest tests/linux/test_nvdaKeyReleasedFirst.py
"""

import time
from collections.abc import Iterator
from pathlib import Path

import desktopSession
import harness
import pytest
from desktopSession import DesktopSession
from test_keys import ENTRY_TEXT, LAYOUTS, Keyboard, KeySession, entryState, waitForEntry
from Xlib import XK, display
from Xlib.ext import xinput


class Listener:
	"""Every key press and release of the master keyboard the window with the focus is given, as an
	application selecting them there has them."""

	def __init__(self) -> None:
		self._display = display.Display()
		self._window = self._display.get_input_focus().focus
		self._window.xinput_select_events(
			[(xinput.AllMasterDevices, xinput.KeyPressMask | xinput.KeyReleaseMask)]
		)
		self._display.sync()
		self._events: list[tuple[str, int]] = []

	def keycode(self, key: str) -> int:
		return self._display.keysym_to_keycode(XK.string_to_keysym(key))

	def events(self) -> list[tuple[str, int]]:
		"""("press" or "release", key code) of each event given so far, in order."""
		self._display.sync()
		while self._display.pending_events():
			event = self._display.next_event()
			if getattr(event, "extension", None) is None:
				continue
			if event.evtype == xinput.KeyPress:
				self._events.append(("press", event.data.detail))
			elif event.evtype == xinput.KeyRelease:
				self._events.append(("release", event.data.detail))
		return list(self._events)

	def close(self) -> None:
		self._display.close()


@pytest.fixture
def desktop(tmp_path: Path) -> Iterator[DesktopSession]:
	with DesktopSession(tmp_path / "desktop") as session:
		yield session


@pytest.fixture
def keyboard() -> Iterator[Keyboard]:
	board = Keyboard()
	yield board
	board.close()


@pytest.mark.parametrize("layoutName", LAYOUTS)
def test_releaseOfAKeptKeyAfterTheNVDAKeyStaysNVDAs(
	desktop: DesktopSession, keyboard: Keyboard, tmp_path: Path, layoutName: str
):
	keys = KeySession(desktop, tmp_path, layoutName)
	listener = Listener()
	try:
		t = listener.keycode("t")
		for _ in range(3):
			mark = desktop.mark()
			keyboard.down(keys.nvda)
			keyboard.down("t")
			time.sleep(0.2)
			# The NVDA key goes up first, as a person's fingers often let go of it.
			keyboard.up(keys.nvda)
			time.sleep(0.05)
			keyboard.up("t")
			desktop.expect("Fixture window", since=mark)
			time.sleep(0.2)
		assert ("release", t) not in listener.events(), "the release of t reached the application"
		assert ("press", t) not in listener.events()
		assert entryState()[0] == "Alice"
		assert not desktopSession.capsLockIsOn()
		# The keyboard is the application's again: a letter types, and NVDA's chord is NVDA's.
		keyboard.press("a")
		waitForEntry("a")
		assert ("release", listener.keycode("a")) in listener.events()
		mark = desktop.mark()
		keyboard.press(keys.chord("t"))
		desktop.expect("Fixture window", since=mark)
		time.sleep(0.3)
		assert entryState()[0] == "a"
	finally:
		listener.close()
	launch = keys.quit()
	launch.assertClean(logNames=("nvda.log",))


TAKER_PLUGIN = """
import time

import globalPluginHandler
import inputCore
from linuxPlatform import inputHook
from logHandler import log

#: F9, which under the NVDA key has NVDA take the whole keyboard, or give it back, before its press is
#: answered, as Remote Access does as NVDA+alt+tab switches to the controlled computer and back.
TRIGGER = 0x78
taking = False


def takes():
	return taking


def onRawKey(vkCode, pressed, **kwargs):
	global taking
	if pressed and vkCode == TRIGGER:
		taking = not taking
		inputHook._changed.set()
		deadline = time.monotonic() + 5
		while inputHook._holding != taking and time.monotonic() < deadline:
			time.sleep(0.01)
		# Until the X thread has taken it, as the watcher hands it the hold.
		inputHook._source._x.awaitCommands(5)
		log.info(f"keyboard taker: holding {inputHook._holding}")
		return False
	# Every key goes to the other computer while the keyboard is taken, as Remote Access sends it.
	return not taking


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	def __init__(self):
		super().__init__()
		inputHook.keyboardTakers.append(takes)
		inputCore.decide_handleRawKey.register(onRawKey)

	def terminate(self):
		inputCore.decide_handleRawKey.unregister(onRawKey)
		inputHook.keyboardTakers.remove(takes)
"""


def takerHooks(directory: Path) -> dict[str, str]:
	hooks = directory / "hooks"
	(hooks / "globalPlugins").mkdir(parents=True)
	(hooks / "synthDrivers").symlink_to(harness.HERE / "synthDrivers")
	(hooks / "globalPlugins" / "keyboardTaker.py").write_text(TAKER_PLUGIN)
	return {"LINDA_TEST_HOOKS_DIR": str(hooks)}


def test_keysTypedWhileNVDATakesTheKeyboardAreNotLeftForTheApplication(
	desktop: DesktopSession, keyboard: Keyboard, tmp_path: Path
):
	"""NVDA taking the whole keyboard before it answers a key kept under the NVDA key, as Remote Access
	does as NVDA+alt+tab switches to the controlled computer, kept that key's grab of its own as well,
	which froze the keyboard: the X server held back every key typed while the other computer had them,
	and gave them all to the application, and to NVDA, once NVDA gave the keyboard back."""
	keys = KeySession(desktop, tmp_path, "desktop", env=takerHooks(tmp_path))
	listener = Listener()
	try:
		launch = desktop.nvda
		keyboard.press(keys.chord("F9"))
		launch.waitForLog("keyboard taker: holding True", 5)
		time.sleep(0.3)
		keyboard.type("xyz")
		time.sleep(0.3)
		keyboard.press(keys.chord("F9"))
		launch.waitForLog("keyboard taker: holding False", 5)
		time.sleep(1)
		typed = {listener.keycode(key) for key in "xyz"}
		assert not [event for event in listener.events() if event[1] in typed], listener.events()
		assert entryState()[0] == ENTRY_TEXT
		# The keyboard is the application's again.
		keyboard.press("a")
		waitForEntry("a")
	finally:
		listener.close()
	launch = keys.quit()
	launch.assertClean(logNames=("nvda.log",))
