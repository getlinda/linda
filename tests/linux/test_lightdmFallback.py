"""Check the LightDM fallback with a silent Linda stand-in and across disable/upgrade/remove."""

import os
import subprocess
from pathlib import Path

import pytest
from test_loginScreen import installReader, loginScreen


def test_silentReaderDoesNotPreventFallback(tmp_path: Path) -> None:
	(tmp_path / "etc/lightdm").mkdir(parents=True)
	installReader(tmp_path)
	loginScreen.setEnabled(True, root=str(tmp_path))
	shim = tmp_path / "etc/linda/greeter-bin/orca"
	binDir = tmp_path / "system-bin"
	binDir.mkdir()
	otherReader = binDir / "orca"
	otherReader.write_text("#!/bin/sh\necho spoken\n")
	otherReader.chmod(0o755)
	env = {**os.environ, "PATH": f"{shim.parent}:{binDir}:/bin"}
	process = subprocess.Popen(["sleep", "20"])
	env["LINDA_GREETER_PID"] = str(process.pid)
	try:
		silent = subprocess.run([shim, "--replace"], env=env, capture_output=True, check=True, timeout=3)
	finally:
		process.terminate()
		process.wait(timeout=4)
	exited = subprocess.run([shim, "--replace"], env=env, capture_output=True, check=True, timeout=3)
	assert exited.stdout == b"spoken\n"
	assert silent.stdout == b"spoken\n"


def test_upgradeReplacesBlockingOrcaShim(tmp_path: Path) -> None:
	(tmp_path / "etc/lightdm").mkdir(parents=True)
	installReader(tmp_path)
	shim = tmp_path / "etc/linda/greeter-bin/orca"
	shim.parent.mkdir(parents=True)
	shim.write_text('#!/bin/sh\nkill -0 "$LINDA_GREETER_PID" 2>/dev/null && exit 0\nexec orca "$@"\n')
	shim.chmod(0o755)
	loginScreen.setEnabled(True, root=str(tmp_path))
	assert "LINDA_GREETER_PID" not in shim.read_text()
	assert "greeter-bin" not in (tmp_path / "etc/linda/greeter-wrapper").read_text()


@pytest.mark.parametrize("greeter", ["lightdm-gtk-greeter", "slick-greeter"])
def test_greeterPreservesBusAndArgsAfterDisableAndRemove(tmp_path: Path, greeter: str) -> None:
	(tmp_path / "etc/lightdm").mkdir(parents=True)
	reader = installReader(tmp_path)
	loginScreen.setEnabled(True, root=str(tmp_path))
	wrapper = tmp_path / "etc/linda/greeter-wrapper"
	wrapper.write_text(loginScreen._lightdmWrapper(str(reader)))
	binDir = tmp_path / "bin"
	binDir.mkdir()
	fakeGreeter = binDir / greeter
	fakeGreeter.write_text('#!/bin/sh\nprintf "%s|%s|%s\\n" "$0" "$*" "$DBUS_SESSION_BUS_ADDRESS"\n')
	fakeGreeter.chmod(0o755)
	env = {**os.environ, "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/test-bus"}

	# After removing Linda while the wrapper is still cached, the greeter still starts intact.
	reader.unlink()
	removed = subprocess.run(
		[str(wrapper), "--linda-session", str(fakeGreeter), "--flag", "value"],
		env=env,
		capture_output=True,
		text=True,
		check=True,
		timeout=5,
	)
	assert removed.stdout == f"{fakeGreeter}|--flag value|unix:path=/tmp/test-bus\n"

	# After disabling Linda, the cached wrapper still starts the greeter with bus and arguments.
	loginScreen.setEnabled(False, root=str(tmp_path))
	disabled = subprocess.run(
		[str(wrapper), "--linda-session", str(fakeGreeter), "--flag", "value"],
		env=env,
		capture_output=True,
		text=True,
		check=True,
		timeout=5,
	)
	assert disabled.stdout == f"{fakeGreeter}|--flag value|unix:path=/tmp/test-bus\n"
