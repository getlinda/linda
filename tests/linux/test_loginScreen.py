"""Tests for cross-distro login screen registration, systemConfig security, and greeter fallback."""

import os
import stat
import subprocess
from pathlib import Path

import harness
import pytest

loginScreen = harness._loadFile("loginScreen", harness.SOURCE / "linuxPlatform/loginScreen.py")
xdg = harness._loadFile("xdg", harness.SOURCE / "linuxPlatform/xdg.py")


def installReader(root: Path) -> Path:
	reader = root / "usr/local/bin/linda"
	for directory in ("usr", "usr/local", "usr/local/bin"):
		(root / directory).mkdir(mode=0o755)
	reader.write_text(
		'#!/bin/sh\necho "$XDG_SESSION_CLASS $* $DBUS_SESSION_BUS_ADDRESS" > started\nexec sleep 5\n'
	)
	reader.chmod(0o755)
	return reader


def test_detectAndConfigureLightdmGtk(tmp_path: Path) -> None:
	(tmp_path / "etc" / "lightdm").mkdir(parents=True)
	assert loginScreen.detectDisplayManagers(str(tmp_path)) == ["lightdm"]
	assert not loginScreen.isEnabled(str(tmp_path))

	with pytest.raises(loginScreen.LoginScreenError, match="system-wide"):
		loginScreen.setEnabled(True, root=str(tmp_path))
	reader = installReader(tmp_path)
	loginScreen.setEnabled(True, root=str(tmp_path))
	assert loginScreen.isEnabled(str(tmp_path))
	wrapper = tmp_path / "etc/linda/greeter-wrapper"
	assert wrapper.read_text() == loginScreen._lightdmWrapper("/usr/local/bin/linda")
	wrapper.write_text(loginScreen._lightdmWrapper(str(reader)))
	subprocess.run(
		[
			str(wrapper),
			"--linda-session",
			"sh",
			"-c",
			"for i in $(seq 100); do [ -s started ] && exit 0; sleep 0.02; done; exit 1",
		],
		check=True,
		cwd=tmp_path,
		timeout=5,
	)
	assert (tmp_path / "started").read_text().strip() == (
		"greeter --secure --disable-addons " + os.environ["DBUS_SESSION_BUS_ADDRESS"]
	)
	loginScreen.setEnabled(False, root=str(tmp_path))
	assert not loginScreen.isEnabled(str(tmp_path))
	assert not (tmp_path / "etc/lightdm/lightdm.conf.d/50-linda.conf").exists()
	assert not (tmp_path / "etc/linda/greeter-bin/orca").exists()
	# Simulate a daemon that still has the old greeter-wrapper setting in memory.
	assert "/bin/linda" not in wrapper.read_text()
	greeter = subprocess.run(
		[str(wrapper), "--linda-session", "printf", "%s", "normal sign-in"],
		check=True,
		capture_output=True,
		text=True,
		timeout=5,
	)
	assert greeter.stdout == "normal sign-in"


def test_detectAndConfigureLightdmSlick(tmp_path: Path) -> None:
	slick = tmp_path / "etc/lightdm/slick-greeter.conf"
	slick.parent.mkdir(parents=True)
	original = "[Greeter]\n# local settings\nscreen-reader = true\n"
	slick.write_text(original)
	legacy = slick.parent / "lightdm-gtk-greeter.conf.d/50-linda.conf"
	legacy.parent.mkdir()
	legacy.write_text("[greeter]\nreader=linda\na11y-states=+reader\n")
	(tmp_path / "etc/gdm3").mkdir()
	(tmp_path / "etc/X11").mkdir()
	(tmp_path / "etc/X11/default-display-manager").write_text("/usr/sbin/lightdm")
	installReader(tmp_path)
	assert not loginScreen.isEnabled(str(tmp_path))
	loginScreen.setEnabled(True, root=str(tmp_path))
	assert loginScreen.isEnabled(str(tmp_path))
	assert not legacy.exists()
	assert not (tmp_path / "etc/dconf").exists()
	loginScreen.setEnabled(False, root=str(tmp_path))
	assert not loginScreen.isEnabled(str(tmp_path))
	assert slick.read_text() == original


def test_detectAndConfigureGdm(tmp_path: Path) -> None:
	(tmp_path / "etc" / "gdm3").mkdir(parents=True)
	assert loginScreen.detectDisplayManagers(str(tmp_path)) == ["gdm"]
	assert not loginScreen.isEnabled(str(tmp_path))

	installReader(tmp_path)
	legacy = tmp_path / "etc/dconf/db/gdm.d/50-linda"
	legacy.parent.mkdir(parents=True)
	legacy.write_text("screen-reader-enabled=true")
	assert not loginScreen.isEnabled(str(tmp_path))
	loginScreen.setEnabled(True, root=str(tmp_path))
	assert loginScreen.isEnabled(str(tmp_path))
	assert not legacy.exists()
	unit = tmp_path / "etc/systemd/user/linda-gdm.service"
	assert "ExecStart=/usr/local/bin/linda --secure --disable-addons" in unit.read_text()
	assert "ConditionUser=|Debian-gdm" in unit.read_text()
	loginScreen.setEnabled(False, root=str(tmp_path))
	assert not loginScreen.isEnabled(str(tmp_path))
	assert not unit.exists()


def test_detectAndConfigureSddm(tmp_path: Path) -> None:
	dmLink = tmp_path / "etc" / "systemd" / "system" / "display-manager.service"
	dmLink.parent.mkdir(parents=True)
	os.symlink("/usr/lib/systemd/system/sddm.service", dmLink)

	assert loginScreen.detectDisplayManagers(str(tmp_path)) == ["sddm"]
	installReader(tmp_path)
	loginScreen.setEnabled(True, root=str(tmp_path))
	assert loginScreen.isEnabled(str(tmp_path))
	dropin = tmp_path / "etc" / "sddm.conf.d" / "50-linda-a11y.conf"
	assert "QT_ACCESSIBILITY=1" in dropin.read_text(encoding="utf-8")
	unit = tmp_path / "etc/systemd/user/linda-sddm.service"
	assert "ConditionUser=sddm" in unit.read_text()
	assert "ExecStart=/usr/local/bin/linda --sddm-greeter" in unit.read_text()
	unit.unlink()
	assert not loginScreen.isEnabled(str(tmp_path))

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

	assert "synth = espeak" in (dest / "nvda.ini").read_text(encoding="utf-8")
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


def test_sddmJoinsOnlyMarkedGreeterDisplay(tmp_path):
	display = harness._loadFile("displayServer", harness.SOURCE / "linuxPlatform/displayServer.py")
	process = tmp_path / "123"
	process.mkdir()
	(process / "exe").symlink_to("/usr/bin/sddm-greeter-qt6")
	env = process / "environ"
	env.write_bytes(b"DISPLAY=:2\0DBUS_SESSION_BUS_ADDRESS=unix:path=/test\0UNRELATED=omit\0")
	assert display.sddmDisplayEnvironment(str(tmp_path)) is None
	env.write_bytes(env.read_bytes() + b"LINDA_SDDM_GREETER=1\0")
	assert display.sddmDisplayEnvironment(str(tmp_path)) == {
		"DISPLAY": ":2",
		"DBUS_SESSION_BUS_ADDRESS": "unix:path=/test",
	}


def test_copyOnlySelectedSectionsAndKeepLastGoodCopy(tmp_path):
	src = tmp_path / "settings"
	src.mkdir()
	dest = tmp_path / "systemConfig"
	ini = src / "nvda.ini"
	ini.write_text(
		"schemaVersion = 25\n[speech]\nsynth = openevv\n[[openevv]]\nvoice = 123\n"
		"[remote]\n[[controlServer]]\nkey = private\n[keyboard]\nkeyboardLayout = desktop\n",
	)
	(src / "history.txt").write_text("private")
	(src / "gestures.ini").write_text("private")
	loginScreen.copySystemConfig(str(src), str(dest), groups=("speech",))
	assert os.listdir(dest) == ["nvda.ini"]
	saved = (dest / "nvda.ini").read_text()
	assert "schemaVersion = 25" in saved
	assert "synth = openevv" in saved and "voice = 123" in saved
	assert "remote" not in saved and "private" not in saved and "keyboard" not in saved
	ini.unlink()
	ini.symlink_to(src / "history.txt")
	with pytest.raises(OSError):
		loginScreen.copySystemConfig(str(src), str(dest))
	assert (dest / "nvda.ini").read_text() == saved


def test_refuseWritableGreeterCodeAndIntermediateSymlinks(tmp_path):
	reader = installReader(tmp_path)
	reader.chmod(0o775)
	with pytest.raises(loginScreen.LoginScreenError, match="administrator-owned"):
		loginScreen._readerCommand(str(tmp_path))
	reader.chmod(0o755)
	real = reader.rename(reader.with_name("real"))
	directory = tmp_path / "writable"
	directory.mkdir()
	directory.chmod(0o777)
	(directory / "shortcut").symlink_to(real)
	reader.symlink_to(directory / "shortcut")
	with pytest.raises(loginScreen.LoginScreenError, match="administrator-owned"):
		loginScreen._readerCommand(str(tmp_path))
	directory.chmod(0o755)
	assert loginScreen._readerCommand(str(tmp_path)) == "/usr/local/bin/linda"
	assert not loginScreen._trustedPath(reader, root=tmp_path, owner=os.getuid() + 1)


def test_pkexecUsesSystemLauncherOnly(monkeypatch):
	calls = []
	monkeypatch.setattr(loginScreen.shutil, "which", lambda name: "/usr/bin/pkexec")
	monkeypatch.setattr(loginScreen, "_readerCommand", lambda root: "/usr/bin/linda")
	monkeypatch.setattr(loginScreen, "_trustedPath", lambda path: True)

	def run(command, **kwargs):
		calls.append(command)
		return subprocess.CompletedProcess(command, 0)

	monkeypatch.setattr(loginScreen.subprocess, "run", run)
	loginScreen._runElevated(["enable"])
	assert calls == [["/usr/bin/pkexec", "/usr/bin/linda", "--apply-login-screen", "enable"]]
	monkeypatch.setattr(loginScreen, "_trustedPath", lambda path: False)
	with pytest.raises(loginScreen.LoginScreenError):
		loginScreen._runElevated(["enable"])
	assert len(calls) == 1


def test_refuseUntrustedInterpreterBeforeRegistration(monkeypatch):
	monkeypatch.setattr(loginScreen, "_trustedPath", lambda path: path != Path(loginScreen.sys.executable))
	with pytest.raises(loginScreen.LoginScreenError, match="interpreter"):
		loginScreen._checkInstalledRuntime()


@pytest.mark.parametrize("dm", ["gdm", "sddm", "plasmalogin"])
def test_greeterServiceRecoveryIsBounded(tmp_path, dm):
	installReader(tmp_path)
	loginScreen._configureService(dm, True, str(tmp_path))
	unit = tmp_path / f"etc/systemd/user/linda-{dm}.service"
	lines = unit.read_text().splitlines()
	assert "Restart=on-failure" in lines
	assert "RestartSec=2" in lines
	assert "StartLimitBurst=3" in lines
	assert "StartLimitIntervalSec=180" in lines
	assert lines.index("StartLimitBurst=3") < lines.index("[Service]") < lines.index("Restart=on-failure")


def test_detectAndConfigurePlasmaLogin(tmp_path: Path) -> None:
	dmLink = tmp_path / "etc/systemd/system/display-manager.service"
	dmLink.parent.mkdir(parents=True)
	dmLink.symlink_to("/usr/lib/systemd/system/plasmalogin.service")

	# Other installed display managers must not override the selected one.
	(tmp_path / "etc/gdm").mkdir()
	(tmp_path / "etc/sddm.conf.d").mkdir()

	root = str(tmp_path)
	assert loginScreen.detectDisplayManagers(root) == ["plasmalogin"]
	assert not loginScreen.isEnabled(root)

	installReader(tmp_path)
	loginScreen.setEnabled(True, root=root)
	assert loginScreen.isEnabled(root)

	unit = tmp_path / "etc/systemd/user/linda-plasmalogin.service"
	dropin = (
		tmp_path
		/ "etc/systemd/user/plasma-login-wayland.target.d"
		/ "50-linda-plasmalogin.service.conf"
	)
	content = unit.read_text()
	assert "ConditionUser=plasmalogin" in content
	assert "PartOf=plasma-login-wayland.target" in content
	assert "After=plasma-login-kwin_wayland.service" in content
	assert "BindsTo=plasma-login-kwin_wayland.service plasma-login.service" in content
	assert "Environment=XDG_SESSION_CLASS=greeter" in content
	assert "ExecStart=/usr/local/bin/linda --secure --disable-addons" in content
	assert dropin.read_text() == "[Unit]\nWants=linda-plasmalogin.service\n"
	assert not (tmp_path / "etc/sddm.conf.d/50-linda-a11y.conf").exists()
	assert not (tmp_path / "etc/systemd/user/linda-gdm.service").exists()

	loginScreen.setEnabled(False, root=root)
	assert not loginScreen.isEnabled(root)
	assert not unit.exists()
	assert not dropin.exists()


def test_detectPlasmaLoginFromConfiguration(tmp_path: Path) -> None:
	config = tmp_path / "etc/plasmalogin.conf"
	config.parent.mkdir()
	config.write_text("[General]\n")
	assert loginScreen.detectDisplayManagers(str(tmp_path)) == ["plasmalogin"]
