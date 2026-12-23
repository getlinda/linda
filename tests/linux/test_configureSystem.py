"""Test native system configuration without modifying the host."""

import runpy
from pathlib import Path
from unittest.mock import patch

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools/configure-system"


def loadHelper():
	return runpy.run_path(str(SCRIPT))


def test_stagedInstallDoesNotConfigureHost(monkeypatch):
	monkeypatch.setenv("DESTDIR", "/temporary/package")
	helper = loadHelper()

	with patch("subprocess.run") as run:
		helper["main"]()
		run.assert_not_called()


def test_unsupportedPrefixRejected(monkeypatch):
	monkeypatch.delenv("DESTDIR", raising=False)
	monkeypatch.setattr("sys.argv", [str(SCRIPT), "/usr/local"])

	helper = loadHelper()

	with patch("subprocess.run") as run:
		with pytest.raises(RuntimeError, match="prefix"):
			helper["main"]()
		run.assert_not_called()


def test_unprivilegedInstallRejected(monkeypatch):
	monkeypatch.delenv("DESTDIR", raising=False)
	monkeypatch.setattr("sys.argv", [str(SCRIPT), "/usr"])

	helper = loadHelper()

	with patch("os.geteuid", return_value=1000), patch("subprocess.run") as run:
		with pytest.raises(RuntimeError, match="root"):
			helper["main"]()
		run.assert_not_called()


@pytest.mark.parametrize("selinux", [False, True])
def test_liveConfiguration(monkeypatch, selinux):
	monkeypatch.delenv("DESTDIR", raising=False)
	monkeypatch.setattr(
		"sys.argv",
		[
			str(SCRIPT),
			"/usr",
			"/usr/libexec/linda/linda-keyd",
		],
	)

	helper = loadHelper()

	def exists(path):
		return str(path) == "/sys/fs/selinux/enforce" and selinux

	with (
		patch("os.geteuid", return_value=0),
		patch.object(Path, "is_dir", return_value=True),
		patch.object(Path, "is_file", return_value=True),
		patch.object(Path, "exists", exists),
		patch.object(Path, "is_symlink", return_value=False),
		patch("shutil.which", return_value="/usr/bin/tool"),
		patch("subprocess.run") as run,
	):
		helper["main"]()

	commands = [call.args[0] for call in run.call_args_list]
	names = [command[0] for command in commands]

	assert "systemd-sysusers" in names
	assert ("modprobe", "uinput") in commands
	assert ("systemctl", "daemon-reload") in commands
	assert ("systemctl", "try-restart", "polkit.service") in commands

	assert not any("linda-keyd.service" in command and command[0] == "systemctl" for command in commands)

	if selinux:
		assert names.index("restorecon") < names.index("semodule")
		assert names.index("restorecon") < names.index("systemd-sysusers")
	else:
		assert "restorecon" not in names
		assert "semodule" not in names


@pytest.mark.parametrize(
	"conflict",
	[
		"/etc/systemd/system/linda-keyd.service",
		"/usr/local/lib/systemd/system/linda-keyd.service",
		"/usr/local/share/polkit-1/actions/io.github.mudb0y.linda.keyd.policy",
	],
)
def test_conflictingInstallationRejected(monkeypatch, conflict):
	monkeypatch.delenv("DESTDIR", raising=False)
	monkeypatch.setattr(
		"sys.argv",
		[str(SCRIPT), "/usr", "/usr/libexec/linda/linda-keyd"],
	)

	helper = loadHelper()

	with (
		patch("os.geteuid", return_value=0),
		patch.object(Path, "is_dir", return_value=True),
		patch.object(Path, "is_file", return_value=True),
		patch.object(Path, "exists", lambda path: str(path) == conflict),
		patch.object(Path, "is_symlink", return_value=False),
		patch("subprocess.run") as run,
	):
		with pytest.raises(RuntimeError, match="Conflicting system integration"):
			helper["main"]()
		run.assert_not_called()


def test_preInstallValidation(monkeypatch):
	monkeypatch.delenv("DESTDIR", raising=False)
	monkeypatch.setattr("sys.argv", [str(SCRIPT), "/usr", "--validate-only"])

	helper = loadHelper()

	with (
		patch("os.geteuid", return_value=0),
		patch.object(Path, "is_dir", return_value=True),
		patch.object(Path, "exists", return_value=False),
		patch.object(Path, "is_symlink", return_value=False),
		patch.object(Path, "is_file", return_value=False),
		patch("shutil.which", return_value="/usr/bin/tool"),
		patch("subprocess.run") as run,
	):
		helper["main"]()
		run.assert_not_called()


def test_stagedPreInstallValidation(monkeypatch):
	monkeypatch.setenv("DESTDIR", "/temporary/package")
	monkeypatch.setattr("sys.argv", [str(SCRIPT), "/usr", "--validate-only"])

	helper = loadHelper()

	with patch("subprocess.run") as run:
		helper["main"]()
		run.assert_not_called()


def test_missingRequiredUtility(monkeypatch):
	monkeypatch.delenv("DESTDIR", raising=False)
	monkeypatch.setattr("sys.argv", [str(SCRIPT), "/usr", "--validate-only"])
	helper = loadHelper()

	with (
		patch("os.geteuid", return_value=0),
		patch.object(Path, "is_dir", return_value=True),
		patch.object(Path, "exists", return_value=False),
		patch.object(Path, "is_symlink", return_value=False),
		patch("shutil.which", return_value=None),
		patch("subprocess.run") as run,
	):
		with pytest.raises(RuntimeError, match="requires systemctl"):
			helper["main"]()
		run.assert_not_called()


def test_validServiceSymlink():
	helper = loadHelper()
	unit = Path("/etc/systemd/system/linda-keyd.service")
	target = Path("/usr/lib/systemd/system/linda-keyd.service")

	with (
		patch.object(Path, "exists", lambda path: path == unit),
		patch.object(Path, "is_symlink", lambda path: path == unit),
		patch.object(Path, "resolve", return_value=target),
	):
		helper["checkConflicts"]()
