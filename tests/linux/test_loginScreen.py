"""Tests for LightDM login screen registration, path checks, and greeter fallback."""

import os
import subprocess
from pathlib import Path

import harness
import pytest

loginScreen = harness._loadFile("loginScreen", harness.SOURCE / "linuxPlatform/loginScreen.py")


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


def test_nonLightdmDisplayManagerIsRejected(tmp_path: Path) -> None:
	(tmp_path / "etc/gdm3").mkdir(parents=True)
	assert loginScreen.detectDisplayManagers(str(tmp_path)) == []
	assert not loginScreen.isEnabled(str(tmp_path))
	with pytest.raises(loginScreen.LoginScreenError, match="LightDM"):
		loginScreen.setEnabled(True, root=str(tmp_path))


def test_refuseWritableGreeterCodeAndIntermediateSymlinks(tmp_path: Path) -> None:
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


def test_pkexecUsesSystemLauncherOnly(monkeypatch: pytest.MonkeyPatch) -> None:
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


def test_refuseUntrustedInterpreterBeforeRegistration(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr(loginScreen, "_trustedPath", lambda path: path != Path(loginScreen.sys.executable))
	with pytest.raises(loginScreen.LoginScreenError, match="interpreter"):
		loginScreen._checkInstalledRuntime()


def test_disableSlickAutoOrcaWritesFalseOnlyWhenTrue(monkeypatch: pytest.MonkeyPatch) -> None:
	calls = []
	monkeypatch.setattr(loginScreen.os.path, "isdir", lambda path: path == "/var/lib/lightdm")
	monkeypatch.setattr(loginScreen.shutil, "which", lambda name: f"/usr/bin/{name}")

	def fakeRun(command, **kwargs):
		calls.append(command)
		if "dconf read" in command[-1]:
			return subprocess.CompletedProcess(command, 0, stdout="true\n", stderr="")
		return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

	monkeypatch.setattr(loginScreen.subprocess, "run", fakeRun)
	loginScreen._disableSlickAutoOrca()
	assert len(calls) == 2
	assert "dconf write /x/dm/slick-greeter/screen-reader false" in calls[1][-1]

	calls.clear()
	monkeypatch.setattr(
		loginScreen.subprocess,
		"run",
		lambda command, **kwargs: (
			calls.append(command) or subprocess.CompletedProcess(command, 0, stdout="false\n", stderr="")
		),
	)
	loginScreen._disableSlickAutoOrca()
	assert len(calls) == 1
