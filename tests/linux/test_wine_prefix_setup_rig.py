"""Rig UI test for Tools -> Wine prefix setup... with a Flatpak Bottles prefix and no system wine."""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path

import harness
import pytest
from desktopSession import DesktopSession
from linuxPlatform.wine import paths

SESSION_CONFIG = harness.HERE / "fixtures" / "sessionConfig" / "nvda.ini"
STARTUP_BOUND = 60.0
EXIT_BOUND = 10.0


def _makeBottlePrefix(home: Path, name: str = "TestBottle") -> Path:
	bottle = home / ".var" / "app" / "com.usebottles.bottles" / "data" / "bottles" / "bottles" / name
	(bottle / "drive_c" / "windows" / "system32").mkdir(parents=True, exist_ok=True)
	(bottle / "drive_c" / "windows" / "syswow64").mkdir(parents=True, exist_ok=True)
	(bottle / "system.reg").write_text(
		"WINE REGISTRY Version 2\n;; All keys relative to \\\\Machine\n\n#arch=win64\n\n"
		'[System\\\\ControlSet001\\\\Services\\\\MountMgr] 1700000000\n"Type"=dword:00000001\n',
		encoding="utf-8",
	)
	(bottle / "bottle.yml").write_text(
		f"Name: {name}\nArch: win64\nRunner: soda-11.0-10\n",
		encoding="utf-8",
	)
	return bottle


def _installStubFlatpak(binDir: Path, logFile: Path) -> None:
	binDir.mkdir(parents=True, exist_ok=True)
	script = binDir / "flatpak"
	script.write_text(
		"#!/bin/sh\n"
		f'printf "%s\\n" "$*" >> "{logFile}"\n'
		'if [ "$1" = "override" ] && [ "$2" = "--user" ] && [ "$3" = "--show" ]; then\n'
		"  exit 0\n"
		"fi\n"
		"exit 0\n",
		encoding="utf-8",
	)
	script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def test_toolsMenuWinePrefixSetupConfiguresFlatpakBottleWithoutWine(
	desktop: DesktopSession,
	tmp_path: Path,
) -> None:
	if paths.resolveWineAssets() is None:
		pytest.skip("Wine PE assets not built in this environment")

	home = tmp_path / "home"
	home.mkdir()
	bottle = _makeBottlePrefix(home, "TestBottle")

	stubBin = tmp_path / "stub_bin"
	flatpakLog = tmp_path / "flatpak.log"
	_installStubFlatpak(stubBin, flatpakLog)

	# Keep existing PATH for Python/GTK/espeak tools, prepend stub_bin so flatpak resolves there,
	# and clear WINELOADER so setup does not rely on system wine.
	env = {
		"HOME": str(home),
		"PATH": f"{stubBin}:{os.environ.get('PATH', '')}",
		"WINELOADER": "",
	}
	desktop.startClient(
		str(harness.HERE / "fixtures" / "apps" / "gtkFixture.py"),
		name="gtkFixture",
	)
	nvda = desktop.startNvda(SESSION_CONFIG, env=env)
	desktop.expect("Fixture window", "Press me button", since=0, timeout=STARTUP_BOUND)

	mark = desktop.mark()
	desktop.press("Insert+n")
	desktop.expect("Preferences", since=mark, timeout=5.0)

	mark = desktop.mark()
	desktop.press("t")
	desktop.expect("View log", since=mark, timeout=5.0)

	mark = desktop.mark()
	desktop.press("p")
	desktop.expect("Wine Prefix Setup", since=mark, timeout=8.0)

	mark = desktop.mark()
	desktop.press("Alt+s")
	desktop.expect("Configured 1 prefix", since=mark, timeout=15.0)

	# Dismiss confirmation message box, then close the Wine Prefix Setup dialog.
	desktop.press("Return")
	time.sleep(0.3)
	desktop.press("Escape")
	desktop.expect("Fixture window", since=mark, timeout=5.0)

	sysReg = (bottle / "system.reg").read_text(encoding="utf-8")
	assert "Services\\\\LindaNcalrpcHost" in sysReg
	assert "Services\\\\LindaWineBridge" in sysReg
	assert (bottle / "drive_c" / "Program Files" / "Linda" / "linda_wine_bridge64.exe").is_file()
	assert (bottle / "drive_c" / "windows" / "system32" / "nvdaControllerClient64.dll").is_file()
	assert flatpakLog.is_file()
	assert "override --user --filesystem=xdg-run/linda:ro com.usebottles.bottles" in flatpakLog.read_text(
		encoding="utf-8"
	)

	desktop.close()
	assert nvda.process.wait(timeout=EXIT_BOUND) == 0
