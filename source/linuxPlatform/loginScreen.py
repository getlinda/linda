"""LightDM startup support for secure Linda greeter sessions (GTK and Slick greeters)."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

#: CLI option handled before startup for elevated LightDM changes via pkexec.
APPLY_OPTION = "--apply-login-screen"

_LIGHTDM_CONF_DROPIN = "etc/lightdm/lightdm.conf.d/50-linda.conf"
_LIGHTDM_GTK_DROPIN = "etc/lightdm/lightdm-gtk-greeter.conf.d/50-linda.conf"
_GREETER_WRAPPER = "etc/linda/greeter-wrapper"
_GREETER_ORCA_SHIM = "etc/linda/greeter-bin/orca"

_ORCA_PASSTHROUGH_SHIM = """#!/bin/sh
# Never block the greeter's own reader recovery, even while Linda is still running.
case "$0" in
    */*) shim_dir=${0%/*} ;;
    *) shim_dir= ;;
esac
new_path=
old_ifs=$IFS
IFS=:
for dir in $PATH; do
    [ -n "$shim_dir" ] && [ "$dir" = "$shim_dir" ] && continue
    new_path=${new_path:+$new_path:}$dir
done
IFS=$old_ifs
PATH=$new_path exec orca "$@"
"""


class LoginScreenError(OSError):
	"""Raised when configuring LightDM sign-in speech fails."""


def _rootPath(root: str, relPath: str) -> str:
	return os.path.join(root, relPath.lstrip("/"))


def _trustedPath(path: Path, *, root: Path = Path("/"), owner: int = 0) -> bool:
	"""Check each component, including intermediate symlinks, before using a system executable."""
	try:
		pending = list(reversed(path.relative_to(root).parts))
		current = root
		links = 0
		while pending:
			part = pending.pop()
			if part == "..":
				if current == root:
					return False
				current = current.parent
				continue
			current /= part
			info = current.lstat()
			if info.st_uid != owner:
				return False
			if stat.S_ISLNK(info.st_mode):
				links += 1
				if links > 40:
					return False
				target = current.readlink()
				current = current.parent
				if target.is_absolute():
					target = target.relative_to(root)
					current = root
				pending.extend(reversed(target.parts))
			elif info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
				# The Nix store is sticky. Only root can replace a root-owned store entry.
				if current != root / "nix/store" or not info.st_mode & stat.S_ISVTX:
					return False
		return True
	except (OSError, ValueError):
		return False


def _readerCommand(root: str) -> str:
	# pkexec's PATH and the signed-in user's profile are both unreliable in a greeter.
	for directory in ("/usr/local/bin", "/usr/bin", "/run/current-system/sw/bin", "/opt/linda/bin"):
		command = f"{directory}/linda"
		path = _rootPath(root, command)
		if os.path.isfile(path) and os.stat(path).st_mode & stat.S_IXOTH:
			if not _trustedPath(
				Path(path), root=Path(root), owner=0 if root == "/" else os.stat(root).st_uid
			):
				raise LoginScreenError(
					"The system Linda launcher and its path must be administrator-owned"
					" and protected from other users.",
				)
			return command
	raise LoginScreenError("Install Linda system-wide before enabling it on the sign-in screen.")


def detectDisplayManagers(root: str = "/") -> list[str]:
	"""Detect whether LightDM is active or configured on this Linux system."""
	dmService = _rootPath(root, "etc/systemd/system/display-manager.service")
	if os.path.islink(dmService):
		target = os.path.basename(os.readlink(dmService)).lower()
		return ["lightdm"] if "lightdm" in target else []

	defaultDm = _rootPath(root, "etc/X11/default-display-manager")
	if os.path.isfile(defaultDm):
		try:
			with open(defaultDm, encoding="utf-8") as handle:
				content = handle.read().strip().lower()
			if content:
				return ["lightdm"] if "lightdm" in content else []
		except OSError:
			pass

	if os.path.isdir(_rootPath(root, "etc/lightdm")):
		return ["lightdm"]
	return []


def _isLightdmEnabled(root: str) -> bool:
	try:
		with open(_rootPath(root, _LIGHTDM_CONF_DROPIN), encoding="utf-8") as handle:
			if f"greeter-wrapper=/{_GREETER_WRAPPER}" not in handle.read().splitlines():
				return False
		wrapper = _rootPath(root, _GREETER_WRAPPER)
		with open(wrapper, encoding="utf-8") as handle:
			return os.access(wrapper, os.X_OK) and handle.read() == _lightdmWrapper(_readerCommand(root))
	except OSError:
		return False


def isEnabled(root: str = "/") -> bool:
	"""Whether Linda is configured to start on the LightDM login screen."""
	return "lightdm" in detectDisplayManagers(root) and _isLightdmEnabled(root)


def _writeFile(path: str, content: str, mode: int = 0o644) -> None:
	parent = os.path.dirname(path)
	os.makedirs(parent, mode=0o755, exist_ok=True)
	tmpPath = f"{path}.tmp.{os.getpid()}"
	with open(tmpPath, "w", encoding="utf-8") as handle:
		handle.write(content)
	os.chmod(tmpPath, mode)
	os.replace(tmpPath, path)


def _removeFile(path: str) -> None:
	try:
		os.remove(path)
	except FileNotFoundError:
		pass


def _lightdmWrapper(command: str | None) -> str:
	# Run *inside* the distribution wrapper so the greeter and Linda share D-Bus.
	# Keep the original greeter command and arguments, even if Linda fails.
	session = """#!/bin/sh
if [ "$1" != --linda-session ]; then
    for session in /usr/lib/lightdm/lightdm-greeter-session /usr/libexec/lightdm-greeter-session; do
        if [ -x "$session" ]; then
            exec "$session" "$0" --linda-session "$@"
        fi
    done
    if [ -z "$DBUS_SESSION_BUS_ADDRESS" ] && command -v dbus-run-session >/dev/null; then
        exec dbus-run-session -- "$0" --linda-session "$@"
    fi
else
    shift
fi
"""
	if command is None:
		# The running daemon keeps the old wrapper path until LightDM restarts.
		# It must still be possible to sign in after disabling or uninstalling Linda.
		return session + 'exec "$@"\n'
	return (
		session
		+ f"""export XDG_SESSION_CLASS=greeter
unset NO_AT_BRIDGE
if [ -x {command} ]; then
    {command} --secure --disable-addons </dev/null &
    reader=$!
    export LINDA_GREETER_PID=$reader
    trap 'kill "$reader" 2>/dev/null || :' EXIT
    trap 'exit 143' TERM
    "$@"
    exit $?
fi
exec "$@"
"""
	)


def _disableSlickAutoOrca() -> None:
	"""Disable Slick Greeter's auto-launched Orca in lightdm's dconf while keeping Super+Alt+S."""
	if not (
		os.path.isdir("/var/lib/lightdm")
		and shutil.which("dconf")
		and shutil.which("dbus-run-session")
		and shutil.which("su")
	):
		return
	try:
		current = subprocess.run(
			["su", "-s", "/bin/sh", "lightdm", "-c", "dconf read /x/dm/slick-greeter/screen-reader"],
			stdin=subprocess.DEVNULL,
			capture_output=True,
			text=True,
			check=False,
		)
		if current.returncode == 0 and current.stdout.strip() == "true":
			subprocess.run(
				[
					"su",
					"-s",
					"/bin/sh",
					"lightdm",
					"-c",
					"dbus-run-session -- dconf write /x/dm/slick-greeter/screen-reader false",
				],
				stdin=subprocess.DEVNULL,
				capture_output=True,
				check=False,
			)
	except OSError:
		pass


def _configureLightdm(enable: bool, root: str) -> None:
	dmDropin = _rootPath(root, _LIGHTDM_CONF_DROPIN)
	wrapper = _rootPath(root, _GREETER_WRAPPER)
	orcaShim = _rootPath(root, _GREETER_ORCA_SHIM)
	if enable:
		command = _readerCommand(root)
		_writeFile(wrapper, _lightdmWrapper(command), mode=0o755)
		# Keep a pass-through shim at the legacy path so a greeter still running
		# under an older cached wrapper can always start Orca, even while Linda is alive.
		_writeFile(orcaShim, _ORCA_PASSTHROUGH_SHIM, mode=0o755)
		_writeFile(dmDropin, f"[Seat:*]\ngreeter-wrapper=/{_GREETER_WRAPPER}\n")
		if root == "/":
			_disableSlickAutoOrca()
	else:
		if os.path.exists(wrapper) or os.path.exists(dmDropin):
			_writeFile(wrapper, _lightdmWrapper(None), mode=0o755)
		_removeFile(dmDropin)
		_removeFile(orcaShim)
	# Remove the previous GTK-only registration. Leave the user's Slick preferences intact.
	_removeFile(_rootPath(root, _LIGHTDM_GTK_DROPIN))


def _checkInstalledRuntime() -> None:
	"""Require an administrator-controlled Python and application before enabling the greeter."""
	app = Path(__file__).parent.parent
	paths = [Path(sys.executable), app / "linda.py", Path(__file__)]
	paths.extend(Path(entry) for entry in sys.path if os.path.exists(entry))
	if not all(_trustedPath(path) for path in paths):
		raise LoginScreenError(
			"Install Linda, its Python interpreter and its dependencies in administrator-owned directories.",
		)


def _applyLocalEnabled(enable: bool, root: str = "/") -> None:
	if enable and root == "/":
		_checkInstalledRuntime()
	if "lightdm" not in detectDisplayManagers(root):
		raise LoginScreenError("LightDM was not detected on this system.")
	_configureLightdm(enable, root)


def _runElevated(args: list[str]) -> None:
	pkexec = shutil.which("pkexec")
	if not pkexec:
		raise LoginScreenError("Administrator privileges are required, and pkexec is not installed.")
	# Never elevate the interpreter or script of a caller's checkout or personal profile.
	if not _trustedPath(Path(pkexec)):
		raise LoginScreenError("A trusted system installation of pkexec is required.")
	cmd = [pkexec, _readerCommand("/"), APPLY_OPTION, *args]
	result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
	if result.returncode == 0:
		return
	if result.returncode in (126, 127):
		raise PermissionError("Administrator authorization was cancelled or denied.")
	detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
	raise LoginScreenError(detail)


def setEnabled(enable: bool, root: str = "/") -> None:
	"""Enable or disable Linda on the LightDM login screen."""
	if root != "/" or os.geteuid() == 0:
		_applyLocalEnabled(enable, root=root)
		return
	_runElevated(["enable" if enable else "disable"])


def main(arguments: list[str]) -> int:
	"""Entry point for ``linda --apply-login-screen <enable|disable>``."""
	if not arguments:
		print("linda: missing --apply-login-screen action", file=sys.stderr)
		return 2
	action = arguments[0]
	try:
		if action == "enable" and len(arguments) == 1:
			_applyLocalEnabled(True)
		elif action == "disable" and len(arguments) == 1:
			_applyLocalEnabled(False)
		else:
			print(f"linda: invalid --apply-login-screen arguments: {arguments}", file=sys.stderr)
			return 2
	except (LoginScreenError, PermissionError, OSError, ValueError) as e:
		print(f"linda: {e}", file=sys.stderr)
		return 1
	return 0
