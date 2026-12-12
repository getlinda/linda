"""Tests for cross-distro login screen registration, systemConfig security, and greeter fallback."""

import os
import stat
from pathlib import Path

import pytest

from linuxPlatform import loginScreen, xdg


def test_detectAndConfigureLightdmGtk(tmp_path: Path) -> None:
	(tmp_path / "etc" / "lightdm").mkdir(parents=True)
	assert loginScreen.detectDisplayManagers(str(tmp_path)) == ["lightdm"]
	assert not loginScreen.isEnabled(str(tmp_path))

	loginScreen.setEnabled(True, root=str(tmp_path))
	assert loginScreen.isEnabled(str(tmp_path))
	dropin = tmp_path / "etc" / "lightdm" / "lightdm-gtk-greeter.conf.d" / "50-linda.conf"
	dmDropin = tmp_path / "etc" / "lightdm" / "lightdm.conf.d" / "50-linda.conf"
	wrapper = tmp_path / "etc" / "linda" / "greeter-wrapper"
	orcaShim = tmp_path / "etc" / "linda" / "greeter-bin" / "orca"
	text = dropin.read_text(encoding="utf-8")
	assert "reader=" in text
	assert "a11y-states=+reader" in text
	assert "greeter-wrapper=/etc/linda/greeter-wrapper" in dmDropin.read_text(encoding="utf-8")
	assert "/etc/linda/greeter-bin" in wrapper.read_text(encoding="utf-8")
	assert "exec " in orcaShim.read_text(encoding="utf-8")

	loginScreen.setEnabled(False, root=str(tmp_path))
	assert not loginScreen.isEnabled(str(tmp_path))
	assert not dropin.exists()
	assert not dmDropin.exists()
	assert not wrapper.exists()
	assert not orcaShim.exists()


def test_detectAndConfigureLightdmSlick(tmp_path: Path) -> None:
	slick = tmp_path / "etc" / "lightdm" / "slick-greeter.conf"
	slick.parent.mkdir(parents=True)
	slick.write_text("[Greeter]\ndraw-user-backgrounds=true\n", encoding="utf-8")

	loginScreen.setEnabled(True, root=str(tmp_path))
	assert loginScreen.isEnabled(str(tmp_path))
	assert "screen-reader = true" in slick.read_text(encoding="utf-8")

	loginScreen.setEnabled(False, root=str(tmp_path))
	assert not loginScreen.isEnabled(str(tmp_path))
	assert "screen-reader" not in slick.read_text(encoding="utf-8")


def test_detectAndConfigureGdm(tmp_path: Path) -> None:
	(tmp_path / "etc" / "gdm3").mkdir(parents=True)
	assert loginScreen.detectDisplayManagers(str(tmp_path)) == ["gdm"]
	assert not loginScreen.isEnabled(str(tmp_path))

	loginScreen.setEnabled(True, root=str(tmp_path))
	assert loginScreen.isEnabled(str(tmp_path))
	profile = tmp_path / "etc" / "dconf" / "profile" / "gdm"
	dropin = tmp_path / "etc" / "dconf" / "db" / "gdm.d" / "50-linda"
	assert "system-db:gdm" in profile.read_text(encoding="utf-8")
	assert "screen-reader-enabled=true" in dropin.read_text(encoding="utf-8")

	loginScreen.setEnabled(False, root=str(tmp_path))
	assert not loginScreen.isEnabled(str(tmp_path))
	assert not dropin.exists()


def test_detectAndConfigureSddm(tmp_path: Path) -> None:
	dmLink = tmp_path / "etc" / "systemd" / "system" / "display-manager.service"
	dmLink.parent.mkdir(parents=True)
	os.symlink("/usr/lib/systemd/system/sddm.service", dmLink)

	assert loginScreen.detectDisplayManagers(str(tmp_path)) == ["sddm"]
	loginScreen.setEnabled(True, root=str(tmp_path))
	assert loginScreen.isEnabled(str(tmp_path))
	dropin = tmp_path / "etc" / "sddm.conf.d" / "50-linda-a11y.conf"
	assert "QT_ACCESSIBILITY=1" in dropin.read_text(encoding="utf-8")

	loginScreen.setEnabled(False, root=str(tmp_path))
	assert not loginScreen.isEnabled(str(tmp_path))
	assert not dropin.exists()


def test_copySystemConfigSecurity(tmp_path: Path) -> None:
	src = tmp_path / "userConfig"
	dest = tmp_path / "etc" / "linda" / "systemConfig"
	(src / "profiles").mkdir(parents=True)
	(src / "speechDicts").mkdir(parents=True)
	(src / "scratchpad").mkdir(parents=True)
	(src / "addons" / "evilAddon").mkdir(parents=True)
	(src / "cache").mkdir(parents=True)

	(src / "nvda.ini").write_text("[speech]\nsynth=espeak\n", encoding="utf-8")
	(src / "profiles" / "work.ini").write_text("[speech]\n", encoding="utf-8")
	(src / "speechDicts" / "default.dic").write_text("# dict\n", encoding="utf-8")
	(src / "scratchpad" / "hack.py").write_text("print('pwn')\n", encoding="utf-8")
	(src / "addons" / "evilAddon" / "globalPlugin.py").write_text("print('pwn')\n", encoding="utf-8")
	(src / "cache" / "state.pickle").write_bytes(b"123")
	(src / "bad.py").write_text("import os\n", encoding="utf-8")
	(src / "bad.so").write_bytes(b"\x7fELF")
	os.symlink("/etc/passwd", src / "leak.ini")

	loginScreen.copySystemConfig(str(src), str(dest), expectedOwnerUid=os.getuid())

	assert (dest / "nvda.ini").read_text(encoding="utf-8") == "[speech]\nsynth=espeak\n"
	assert (dest / "profiles" / "work.ini").is_file()
	assert (dest / "speechDicts" / "default.dic").is_file()
	assert not (dest / "scratchpad").exists()
	assert not (dest / "addons").exists()
	assert not (dest / "cache").exists()
	assert not (dest / "bad.py").exists()
	assert not (dest / "bad.so").exists()
	assert not (dest / "leak.ini").exists()
	assert stat.S_IMODE((dest / "nvda.ini").stat().st_mode) == 0o644
	assert stat.S_IMODE(dest.stat().st_mode) == 0o755

	with pytest.raises(PermissionError):
		loginScreen.copySystemConfig(str(src), str(dest), expectedOwnerUid=os.getuid() + 1)

	symlinkSrc = tmp_path / "symlinkSrc"
	os.symlink(src, symlinkSrc)
	with pytest.raises(loginScreen.LoginScreenError):
		loginScreen.copySystemConfig(str(symlinkSrc), str(dest))


def test_greeterConfigDirSelectionAndFallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
	sysCfg = tmp_path / "systemConfig"
	sysCfg.mkdir()
	monkeypatch.setenv(xdg.SYSTEM_CONFIG_DIR_VARIABLE, str(sysCfg))
	path, isTemp = xdg.greeterConfigDir()
	assert path == str(sysCfg)
	assert not isTemp

	# When systemConfig is absent and user config is writable, use userConfigDir.
	monkeypatch.setenv(xdg.SYSTEM_CONFIG_DIR_VARIABLE, str(tmp_path / "missingSystemConfig"))
	userHome = tmp_path / "configHome"
	monkeypatch.setenv("XDG_CONFIG_HOME", str(userHome))
	path, isTemp = xdg.greeterConfigDir()
	assert path == str(userHome / xdg.appDirName)
	assert not isTemp

	# When user config is not writable, fall back to a temporary directory.
	readonlyFile = tmp_path / "notADir"
	readonlyFile.write_text("x", encoding="utf-8")
	monkeypatch.setenv("XDG_CONFIG_HOME", str(readonlyFile))
	monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))
	(tmp_path / "runtime").mkdir()
	path, isTemp = xdg.greeterConfigDir()
	assert isTemp
	assert os.path.isdir(path)
	os.rmdir(path)
