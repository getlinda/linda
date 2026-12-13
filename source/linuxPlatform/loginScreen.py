"""Display manager startup and saved settings for secure Linda sessions."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

#: CLI option handled before startup for elevated login-screen changes via pkexec.
APPLY_OPTION = "--apply-login-screen"

_LIGHTDM_CONF_DROPIN = "etc/lightdm/lightdm.conf.d/50-linda.conf"
_LIGHTDM_GTK_DROPIN = "etc/lightdm/lightdm-gtk-greeter.conf.d/50-linda.conf"
_GREETER_WRAPPER = "etc/linda/greeter-wrapper"
_GREETER_ORCA_SHIM = "etc/linda/greeter-bin/orca"
_GDM_DCONF_DROPIN = "etc/dconf/db/gdm.d/50-linda"
_SDDM_DROPIN = "etc/sddm.conf.d/50-linda-a11y.conf"

#: Top-level directories in user config excluded from systemConfig for security.
_EXCLUDED_TOP_DIRS = frozenset({"scratchpad", "addons", "addonStore", "updates", "cache", "__pycache__"})
#: File extensions excluded from systemConfig so no code or binaries are copied.
_EXCLUDED_EXTENSIONS = frozenset(
	{".exe", ".dll", ".so", ".dylib", ".py", ".pyc", ".pyo", ".sh", ".bash", ".bin"}
)


class LoginScreenError(OSError):
	"""Raised when configuring the login screen or copying system configuration fails."""


def _rootPath(root: str, relPath: str) -> str:
	return os.path.join(root, relPath.lstrip("/"))


def _readerCommand(root: str) -> str:
	# pkexec's PATH and the signed-in user's profile are both unreliable in a greeter.
	for directory in ("/usr/local/bin", "/usr/bin", "/run/current-system/sw/bin", "/opt/linda/bin"):
		command = f"{directory}/linda"
		path = _rootPath(root, command)
		if os.path.isfile(path) and os.stat(path).st_mode & stat.S_IXOTH:
			return command
	raise LoginScreenError("Install Linda system-wide before enabling it on the sign-in screen.")


def detectDisplayManagers(root: str = "/") -> list[str]:
	"""Detect active or configured display managers on this Linux system."""
	detected: list[str] = []

	def _add(name: str) -> None:
		if name not in detected:
			detected.append(name)

	dmService = _rootPath(root, "etc/systemd/system/display-manager.service")
	if os.path.islink(dmService):
		target = os.path.basename(os.readlink(dmService)).lower()
		for dm in ("lightdm", "gdm", "sddm"):
			if dm in target:
				_add(dm)

	if detected:
		return detected

	defaultDm = _rootPath(root, "etc/X11/default-display-manager")
	if os.path.isfile(defaultDm):
		try:
			with open(defaultDm, encoding="utf-8") as handle:
				content = handle.read().strip().lower()
			for dm in ("lightdm", "gdm", "sddm"):
				if dm in content:
					_add(dm)
		except OSError:
			pass

	if detected:
		return detected

	if os.path.isdir(_rootPath(root, "etc/lightdm")):
		_add("lightdm")
	if os.path.isdir(_rootPath(root, "etc/gdm")) or os.path.isdir(_rootPath(root, "etc/gdm3")):
		_add("gdm")
	if os.path.isdir(_rootPath(root, "etc/sddm.conf.d")) or os.path.isfile(_rootPath(root, "etc/sddm.conf")):
		_add("sddm")

	return detected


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


def _serviceFiles(dm: str, root: str) -> dict[Path, str]:
	"""A user service restricted to the greeter account, never a root display setup hook."""
	command = _readerCommand(root)
	units = Path(root, "etc/systemd/user")
	name = f"linda-{dm}.service"
	files = {}
	if dm == "gdm":
		target = "graphical-session.target"
		conditions = "ConditionUser=|gdm\nConditionUser=|Debian-gdm\nConditionUser=|gdm-greeter"
		args = "--secure --disable-addons"
	else:
		target = "default.target"
		conditions = "ConditionUser=sddm"
		args = "--sddm-greeter"
		files[Path(root, _SDDM_DROPIN)] = (
			"[General]\nGreeterEnvironment=QT_ACCESSIBILITY=1,QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1,"
			"LINDA_SDDM_GREETER=1\n"
		)
	files[units / name] = (
		f"[Unit]\nDescription=Linda on the {dm.upper()} login screen\n{conditions}\nPartOf={target}\n"
		f"[Service]\nEnvironment=XDG_SESSION_CLASS=greeter\nExecStart={command} {args}\n"
	)
	files[units / f"{target}.d/50-{name}.conf"] = f"[Unit]\nWants={name}\n"
	return files


def _serviceEnabled(dm: str, root: str) -> bool:
	try:
		return all(path.read_text(encoding="utf-8") == data for path, data in _serviceFiles(dm, root).items())
	except (OSError, UnicodeError):
		return False


def isEnabled(root: str = "/") -> bool:
	"""Whether Linda is configured to start or expose accessibility on the detected login screen."""
	dms = detectDisplayManagers(root)
	if not dms:
		return False
	for dm in dms:
		if dm == "lightdm" and _isLightdmEnabled(root):
			return True
		if dm in ("gdm", "sddm") and _serviceEnabled(dm, root):
			return True
	return False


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


def _lightdmWrapper(command: str) -> str:
	# Run *inside* the distribution wrapper so the greeter and Linda share D-Bus.
	# Keep the original greeter command and arguments, even if Linda fails.
	return f"""#!/bin/sh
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
export XDG_SESSION_CLASS=greeter
unset NO_AT_BRIDGE
if [ -x {command} ]; then
    {command} --secure --disable-addons </dev/null &
    reader=$!
    export LINDA_GREETER_PID=$reader
    export PATH="/etc/linda/greeter-bin:$PATH"
    trap 'kill "$reader" 2>/dev/null || :' EXIT
    trap 'exit 143' TERM
    "$@"
    exit $?
fi
exec "$@"
"""


def _configureLightdm(enable: bool, root: str) -> None:
	dmDropin = _rootPath(root, _LIGHTDM_CONF_DROPIN)
	wrapper = _rootPath(root, _GREETER_WRAPPER)
	orcaShim = _rootPath(root, _GREETER_ORCA_SHIM)
	if enable:
		command = _readerCommand(root)
		_writeFile(wrapper, _lightdmWrapper(command), mode=0o755)
		# Slick may independently request "orca --replace". Avoid double speech,
		# but leave its original reader available if Linda has already exited.
		_writeFile(
			orcaShim,
			'#!/bin/sh\nkill -0 "$LINDA_GREETER_PID" 2>/dev/null && exit 0\n'
			'PATH=${PATH#*:}\nexec orca "$@"\n',
			mode=0o755,
		)
		_writeFile(dmDropin, f"[Seat:*]\ngreeter-wrapper=/{_GREETER_WRAPPER}\n")
	else:
		_removeFile(dmDropin)
		_removeFile(wrapper)
		_removeFile(orcaShim)
	# Remove the previous GTK-only registration. Leave the user's Slick preferences intact.
	_removeFile(_rootPath(root, _LIGHTDM_GTK_DROPIN))


def _configureService(dm: str, enable: bool, root: str) -> None:
	if enable:
		if root == "/" and not os.path.isdir("/run/systemd/system"):
			raise LoginScreenError(f"Linda requires systemd user sessions for {dm.upper()} sign-in.")
		for path, data in _serviceFiles(dm, root).items():
			_writeFile(str(path), data)
	else:
		target = "graphical-session.target" if dm == "gdm" else "default.target"
		name = f"linda-{dm}.service"
		_removeFile(_rootPath(root, f"etc/systemd/user/{target}.d/50-{name}.conf"))
		_removeFile(_rootPath(root, f"etc/systemd/user/{name}"))
		if dm == "sddm":
			_removeFile(_rootPath(root, _SDDM_DROPIN))
	# Retire the old switch that launched GNOME's default reader alongside Linda.
	legacy = _rootPath(root, _GDM_DCONF_DROPIN)
	if dm == "gdm" and os.path.isfile(legacy):
		_removeFile(legacy)
		if (
			root == "/"
			and shutil.which("dconf")
			and subprocess.run(["dconf", "update"], check=False, capture_output=True).returncode
		):
			raise LoginScreenError("Could not update the GDM settings database.")


def _applyLocalEnabled(enable: bool, root: str = "/") -> None:
	dms = detectDisplayManagers(root)
	if not dms:
		raise LoginScreenError("No supported display manager (LightDM, GDM, or SDDM) was detected.")
	for dm in dms:
		if dm == "lightdm":
			_configureLightdm(enable, root)
		else:
			_configureService(dm, enable, root)


def _runElevated(args: list[str]) -> None:
	pkexec = shutil.which("pkexec")
	if not pkexec:
		raise LoginScreenError("Administrator privileges are required, and pkexec is not installed.")
	scriptPath = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "linda.py"))
	cmd = [pkexec, sys.executable, "-I", scriptPath, APPLY_OPTION, *args]
	result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
	if result.returncode == 0:
		return
	if result.returncode in (126, 127):
		raise PermissionError("Administrator authorization was cancelled or denied.")
	detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
	raise LoginScreenError(detail)


def setEnabled(enable: bool, root: str = "/") -> None:
	"""Enable or disable Linda on the detected display manager's login screen."""
	if root != "/" or os.geteuid() == 0:
		_applyLocalEnabled(enable, root=root)
		return
	_runElevated(["enable" if enable else "disable"])


def copySystemConfig(
	fromPath: str,
	toPath: str | None = None,
	*,
	expectedOwnerUid: int | None = None,
) -> None:
	"""Securely copy safe user configuration files to the system-wide greeter config directory.

	Never follows symlinks, skips add-ons, scratchpad, caches, and executable/script files,
	and writes atomically via a staging directory.
	"""
	if not os.path.isabs(fromPath):
		raise LoginScreenError("Source configuration path must be absolute.")
	if os.path.islink(fromPath) or not os.path.isdir(fromPath):
		raise LoginScreenError(f"Source configuration directory does not exist: {fromPath}")
	if expectedOwnerUid is not None:
		srcStat = os.lstat(fromPath)
		if srcStat.st_uid != expectedOwnerUid:
			raise PermissionError("Source configuration directory is not owned by the requesting user.")

	if toPath is None:
		from linuxPlatform import xdg

		toPath = xdg.systemConfigDir()
	destRoot = toPath
	realSourceRoot = os.path.realpath(fromPath)
	parentDir = os.path.dirname(destRoot)
	os.makedirs(parentDir, mode=0o755, exist_ok=True)
	stagingDir = f"{destRoot}.tmp.{os.getpid()}"
	shutil.rmtree(stagingDir, ignore_errors=True)
	os.makedirs(stagingDir, mode=0o755, exist_ok=True)

	try:
		for curSourceDir, subDirs, files in os.walk(fromPath, followlinks=False):
			if os.path.islink(curSourceDir):
				subDirs.clear()
				continue
			if os.path.realpath(curSourceDir) != realSourceRoot and not os.path.realpath(
				curSourceDir
			).startswith(realSourceRoot + os.sep):
				subDirs.clear()
				continue

			if curSourceDir == fromPath:
				subDirs[:] = [
					d
					for d in subDirs
					if d not in _EXCLUDED_TOP_DIRS and not os.path.islink(os.path.join(curSourceDir, d))
				]
				curDestDir = stagingDir
			else:
				subDirs[:] = [d for d in subDirs if not os.path.islink(os.path.join(curSourceDir, d))]
				relDir = os.path.relpath(curSourceDir, fromPath)
				curDestDir = os.path.join(stagingDir, relDir)

			os.makedirs(curDestDir, mode=0o755, exist_ok=True)
			os.chmod(curDestDir, 0o755)

			for filename in files:
				srcFile = os.path.join(curSourceDir, filename)
				if os.path.islink(srcFile):
					continue
				if os.path.splitext(filename)[1].lower() in _EXCLUDED_EXTENSIONS:
					continue
				try:
					fileStat = os.lstat(srcFile)
				except OSError:
					continue
				if not stat.S_ISREG(fileStat.st_mode):
					continue
				destFile = os.path.join(curDestDir, filename)
				shutil.copyfile(srcFile, destFile)
				os.chmod(destFile, 0o644)

		backupDir = f"{destRoot}.old.{os.getpid()}"
		shutil.rmtree(backupDir, ignore_errors=True)
		if os.path.exists(destRoot) or os.path.islink(destRoot):
			os.replace(destRoot, backupDir)
		os.replace(stagingDir, destRoot)
		shutil.rmtree(backupDir, ignore_errors=True)
	except BaseException:
		shutil.rmtree(stagingDir, ignore_errors=True)
		raise


def copyCurrentConfigToSystem(fromPath: str | None = None) -> None:
	"""Copy the current user's configuration to the system-wide login screen config."""
	import NVDAState

	from linuxPlatform import xdg

	src = fromPath or NVDAState.WritePaths.configDir or xdg.userConfigDir()
	if os.geteuid() == 0:
		copySystemConfig(src)
		return
	_runElevated(["copy", src])


def main(arguments: list[str]) -> int:
	"""Entry point for ``linda --apply-login-screen <enable|disable|copy <dir>>``."""
	if not arguments:
		print("linda: missing --apply-login-screen action", file=sys.stderr)
		return 2
	action = arguments[0]
	try:
		if action == "enable" and len(arguments) == 1:
			_applyLocalEnabled(True)
		elif action == "disable" and len(arguments) == 1:
			_applyLocalEnabled(False)
		elif action == "copy" and len(arguments) == 2:
			pkexecUid = os.environ.get("PKEXEC_UID")
			expectedUid = int(pkexecUid) if pkexecUid and pkexecUid.isdigit() else None
			copySystemConfig(arguments[1], expectedOwnerUid=expectedUid)
		else:
			print(f"linda: invalid --apply-login-screen arguments: {arguments}", file=sys.stderr)
			return 2
	except (LoginScreenError, PermissionError, OSError, ValueError) as e:
		print(f"linda: {e}", file=sys.stderr)
		return 1
	return 0
