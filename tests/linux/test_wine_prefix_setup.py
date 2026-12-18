"""Unit tests for universal Wine prefix discovery, Flatpak permissions, and wine-less setup."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from linuxPlatform.wine import paths, prefixes, setup


def _makeInitializedPrefix(prefix: Path, *, arch: str = "win64") -> None:
	(prefix / "drive_c" / "windows" / "system32").mkdir(parents=True, exist_ok=True)
	if arch == "win64":
		(prefix / "drive_c" / "windows" / "syswow64").mkdir(parents=True, exist_ok=True)
	(prefix / "system.reg").write_text(
		f"WINE REGISTRY Version 2\n;; All keys relative to \\\\Machine\n\n#arch={arch}\n\n"
		'[System\\\\ControlSet001\\\\Services\\\\MountMgr] 1700000000\n"Type"=dword:00000001\n',
		encoding="utf-8",
	)


def _installStubFlatpak(binDir: Path, logFile: Path, *, showOut: str = "") -> None:
	binDir.mkdir(parents=True, exist_ok=True)
	script = binDir / "flatpak"
	script.write_text(
		"#!/bin/sh\n"
		f'printf "%s\\n" "$*" >> "{logFile}"\n'
		'if [ "$1" = "override" ] && [ "$2" = "--user" ] && [ "$3" = "--show" ]; then\n'
		f'  printf "%s\\n" "{showOut}"\n'
		"  exit 0\n"
		"fi\n"
		"exit 0\n",
		encoding="utf-8",
	)
	script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def test_scanKnownPrefixesFindsBottlesSteamLutrisHeroicAndWine(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	home = tmp_path / "home"
	home.mkdir()
	monkeypatch.setenv("HOME", str(home))
	monkeypatch.delenv("WINEPREFIX", raising=False)
	monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

	# 1. Flatpak Bottles
	fpBottle = home / ".var" / "app" / "com.usebottles.bottles" / "data" / "bottles" / "bottles" / "Gameing"
	_makeInitializedPrefix(fpBottle, arch="win64")
	(fpBottle / "bottle.yml").write_text(
		"Name: My Gameing Bottle\nArch: win64\nRunner: soda-11.0-10\n",
		encoding="utf-8",
	)

	# 2. Native Bottles
	natBottle = home / ".local" / "share" / "bottles" / "bottles" / "Work"
	_makeInitializedPrefix(natBottle, arch="win32")
	(natBottle / "bottle.yml").write_text("Name: Work\nArch: win32\n", encoding="utf-8")

	# 3. Steam / Proton with extra library folder
	steamRoot = home / ".local" / "share" / "Steam" / "steamapps"
	steamRoot.mkdir(parents=True)
	extraLib = tmp_path / "SteamLib"
	(steamRoot / "libraryfolders.vdf").write_text(
		f'"libraryfolders"\n{{\n\t"0"\n\t{{\n\t\t"path"\t\t"{extraLib}"\n\t}}\n}}\n',
		encoding="utf-8",
	)
	(extraLib / "steamapps").mkdir(parents=True)
	(extraLib / "steamapps" / "appmanifest_413150.acf").write_text(
		'"AppState"\n{\n\t"appid"\t\t"413150"\n\t"name"\t\t"Stardew Valley"\n}\n',
		encoding="utf-8",
	)
	steamPfx = extraLib / "steamapps" / "compatdata" / "413150" / "pfx"
	_makeInitializedPrefix(steamPfx, arch="win64")

	# 4. Lutris
	lutrisDir = home / ".local" / "share" / "lutris" / "games"
	lutrisDir.mkdir(parents=True)
	lutrisPfx = tmp_path / "LutrisGame"
	_makeInitializedPrefix(lutrisPfx, arch="win64")
	(lutrisDir / "my-game.yml").write_text(
		f"name: Lutris Game\ngame:\n  prefix: {lutrisPfx}\n",
		encoding="utf-8",
	)

	# 5. Heroic
	heroicPfx = home / "Games" / "Heroic" / "Prefixes" / "HeroGame"
	_makeInitializedPrefix(heroicPfx, arch="win64")

	# 6. Default ~/.wine
	_makeInitializedPrefix(home / ".wine", arch="win64")

	found = prefixes.scanKnownPrefixes()
	bySource = {e.source: e for e in found}
	assert "bottles-flatpak" in bySource
	assert bySource["bottles-flatpak"].name == "My Gameing Bottle"
	assert bySource["bottles-flatpak"].flatpakAppId == "com.usebottles.bottles"
	assert bySource["bottles-flatpak"].arch == "win64"

	assert "bottles" in bySource
	assert bySource["bottles"].arch == "win32"

	assert "steam" in bySource
	assert bySource["steam"].name == "Stardew Valley"

	assert "lutris" in bySource
	assert bySource["lutris"].name == "Lutris Game"

	assert "heroic" in bySource
	assert bySource["heroic"].name == "HeroGame"

	assert "wine" in bySource
	assert bySource["wine"].name == "Default (.wine)"


def test_setupAndUnsetupFlatpakPrefixWithoutSystemWine(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	if paths.resolveWineAssets() is None:
		pytest.skip("Wine PE assets not built in this environment")

	home = tmp_path / "home"
	home.mkdir()
	monkeypatch.setenv("HOME", str(home))
	monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
	monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
	monkeypatch.delenv("WINELOADER", raising=False)

	binDir = tmp_path / "bin"
	flatpakLog = tmp_path / "flatpak.log"
	_installStubFlatpak(binDir, flatpakLog)
	# Ensure NO wine binary exists on PATH.
	monkeypatch.setenv("PATH", str(binDir))

	bottle = home / ".var" / "app" / "com.usebottles.bottles" / "data" / "bottles" / "bottles" / "TestBottle"
	_makeInitializedPrefix(bottle, arch="win64")

	res = setup.setupPrefix(bottle)
	assert res["arch"] == "win64"
	assert res["wine"] is None
	assert res["servicesUpdated"] is True
	assert res["flatpakAppId"] == "com.usebottles.bottles"
	assert res["flatpakPermissionsUpdated"] is True

	sysReg = (bottle / "system.reg").read_text(encoding="utf-8")
	assert "Services\\\\LindaNcalrpcHost" in sysReg
	assert "Services\\\\LindaWineBridge" in sysReg
	assert (bottle / "drive_c" / "Program Files" / "Linda" / "linda_wine_bridge64.exe").is_file()
	assert (bottle / "drive_c" / "windows" / "system32" / "nvdaControllerClient64.dll").is_file()
	assert (bottle / "drive_c" / "windows" / "syswow64" / "nvdaControllerClient32.dll").is_file()
	assert prefixes.computePrefixStatus(bottle, "win64") == "configured"

	logLines = flatpakLog.read_text(encoding="utf-8").splitlines()
	assert any(
		"override --user --filesystem=xdg-run/linda:ro com.usebottles.bottles" in line for line in logLines
	)

	unres = setup.unsetupPrefix(bottle)
	assert unres["removedServices"] is True
	sysRegAfter = (bottle / "system.reg").read_text(encoding="utf-8")
	assert "LindaNcalrpcHost" not in sysRegAfter
	assert "LindaWineBridge" not in sysRegAfter
	assert not (bottle / "drive_c" / "Program Files" / "Linda").exists()


def test_setupRefusesOfflineEditWhenWineserverIsRunningWithoutWine(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	if paths.resolveWineAssets() is None:
		pytest.skip("Wine PE assets not built in this environment")

	monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
	monkeypatch.setenv("PATH", "")
	monkeypatch.delenv("WINELOADER", raising=False)
	monkeypatch.setattr(prefixes, "isPrefixRunning", lambda _p: True)

	pfx = tmp_path / "running_pfx"
	_makeInitializedPrefix(pfx, arch="win64")
	origReg = (pfx / "system.reg").read_text(encoding="utf-8")

	with pytest.raises(FileNotFoundError):
		setup.setupPrefix(pfx, configureFlatpak=False)

	assert (pfx / "system.reg").read_text(encoding="utf-8") == origReg


def test_arbitratorRecognizesProtonAndWineWmClasses() -> None:
	from linuxPlatform.wine import arbitrator

	assert arbitrator._isExeWmClass(("steam_proton", "steam_proton"))
	assert arbitrator._isExeWmClass(("steam_app_413150",))
	assert arbitrator._isExeWmClass(("notepad.exe", "Wine"))
	assert not arbitrator._isExeWmClass(("firefox", "Navigator"))
