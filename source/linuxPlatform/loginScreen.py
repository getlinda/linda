"""Display manager startup and saved settings for secure Linda sessions."""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

#: CLI option handled before startup for elevated login-screen changes via pkexec.
APPLY_OPTION = "--apply-login-screen"

_LIGHTDM_CONF_DROPIN = "etc/lightdm/lightdm.conf.d/50-linda.conf"
_LIGHTDM_GTK_DROPIN = "etc/lightdm/lightdm-gtk-greeter.conf.d/50-linda.conf"
_GREETER_WRAPPER = "etc/linda/greeter-wrapper"
_GREETER_ORCA_SHIM = "etc/linda/greeter-bin/orca"
_GDM_DCONF_DROPIN = "etc/dconf/db/gdm.d/50-linda"
_SDDM_DROPIN = "etc/sddm.conf.d/50-linda-a11y.conf"

# Only the selected sections are public. In particular, never publish Remote Access keys.
_COPY_SECTIONS = {
	"speech": ("speech", "audio"),
	"braille": ("braille",),
	"keyboard": ("keyboard", "inputComposition"),
	"general": ("general", "presentation", "mouse", "reviewCursor", "documentFormatting"),
}
COPY_GROUPS = (*_COPY_SECTIONS, "profiles", "dictionaries")


class LoginScreenError(OSError):
	"""Raised when configuring the login screen or copying system configuration fails."""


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
			# The Nix store is sticky. Only root can replace a root-owned store entry.
			elif info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and (
				current != root / "nix/store" or not info.st_mode & stat.S_ISVTX
			):
				return False
		return True
	except (OSError, ValueError):
		return False


def _protectedConfigTree(path: Path, *, owner: int = 0) -> bool:
	"""Validate a read-only system configuration tree without following symlinks."""
	try:
		if not path.is_absolute() or ".." in path.parts:
			return False
		for parent in (*reversed(path.parents), path):
			info = parent.lstat()
			if (
				not stat.S_ISDIR(info.st_mode)
				or info.st_uid != owner
				or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
			):
				return False

		def raiseWalkError(error):
			raise error

		for directory, dirs, files in os.walk(path, followlinks=False, onerror=raiseWalkError):
			for name in dirs + files:
				info = (Path(directory) / name).lstat()
				if info.st_uid != owner:
					return False
				if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
					return False
				if name in dirs:
					if not stat.S_ISDIR(info.st_mode):
						return False
				elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
					return False
		return True
	except (OSError, ValueError):
		return False


def canLoadGreeterAddons(configDir: str) -> bool:
	"""Allow approved add-ons only in a protected, non-root greeter session."""
	from linuxPlatform import session, xdg

	if os.getuid() == 0 or os.geteuid() == 0 or not session.isGreeter():
		return False
	path = Path(configDir)
	if path != Path(xdg.systemConfigDir()):
		return False
	if not _protectedConfigTree(path):
		return False
	return (path / "addons").is_dir()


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
	"""Detect active or configured display managers on this Linux system."""
	detected: list[str] = []

	def _add(name: str) -> None:
		if name not in detected:
			detected.append(name)

	dmService = _rootPath(root, "etc/systemd/system/display-manager.service")
	if os.path.islink(dmService):
		target = os.path.basename(os.readlink(dmService)).lower()
		for dm in ("lightdm", "gdm", "sddm", "plasmalogin"):
			if dm in target:
				_add(dm)

	if detected:
		return detected

	defaultDm = _rootPath(root, "etc/X11/default-display-manager")
	if os.path.isfile(defaultDm):
		try:
			with open(defaultDm, encoding="utf-8") as handle:
				content = handle.read().strip().lower()
			for dm in ("lightdm", "gdm", "sddm", "plasmalogin"):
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

	if os.path.isdir(_rootPath(root, "etc/plasmalogin")) or os.path.isfile(
		_rootPath(root, "etc/plasmalogin.conf")
	):
		_add("plasmalogin")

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


def _serviceTarget(dm: str) -> str:
	return {
		"gdm": "graphical-session.target",
		"sddm": "default.target",
		"plasmalogin": "plasma-login-wayland.target",
	}[dm]


def _serviceFiles(dm: str, root: str) -> dict[Path, str]:
	"""A user service restricted to the greeter account, never a root display setup hook."""
	command = _readerCommand(root)
	units = Path(root, "etc/systemd/user")
	name = f"linda-{dm}.service"
	files = {}
	target = _serviceTarget(dm)
	if dm == "gdm":
		conditions = "ConditionUser=|gdm\nConditionUser=|Debian-gdm\nConditionUser=|gdm-greeter"
		args = "--secure"
	elif dm == "plasmalogin":
		conditions = (
			"ConditionUser=plasmalogin\n"
			"After=plasma-login-kwin_wayland.service\n"
			"BindsTo=plasma-login-kwin_wayland.service plasma-login.service"
		)
		args = "--secure"
	else:
		conditions = "ConditionUser=sddm"
		args = "--sddm-greeter"
		files[Path(root, _SDDM_DROPIN)] = (
			"[General]\nGreeterEnvironment=QT_ACCESSIBILITY=1,QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1,"
			"LINDA_SDDM_GREETER=1\n"
		)
	files[units / name] = (
		f"[Unit]\nDescription=Linda on the {dm.upper()} login screen\n{conditions}\nPartOf={target}\n"
		# Allow recovery from a reader crash, but bound retries even when SDDM
		# spends the full 30 seconds waiting for a display on every attempt.
		"StartLimitIntervalSec=180\nStartLimitBurst=3\n"
		f"[Service]\nEnvironment=XDG_SESSION_CLASS=greeter\nExecStart={command} {args}\n"
		"Restart=on-failure\nRestartSec=2\n"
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
		if _needsRefresh(dm, root):
			return True
		if dm == "lightdm" and _isLightdmEnabled(root):
			return True
		if dm in ("gdm", "sddm", "plasmalogin") and _serviceEnabled(dm, root):
			return True
	return False


def _legacyConfiguration(dm: str, root: str) -> dict[Path, str]:
	"""Recognize the generated configuration used before selective add-on support."""
	if dm == "lightdm":
		command = _readerCommand(root)
		return {
			Path(root, _LIGHTDM_CONF_DROPIN): f"[Seat:*]\ngreeter-wrapper=/{_GREETER_WRAPPER}\n",
			Path(root, _GREETER_WRAPPER): _lightdmWrapper(command).replace(
				f"{command} --secure </dev/null",
				f"{command} --secure --disable-addons </dev/null",
			),
		}
	files = _serviceFiles(dm, root)
	if dm != "sddm":
		unit = Path(root, f"etc/systemd/user/linda-{dm}.service")
		files[unit] = files[unit].replace(" --secure\n", " --secure --disable-addons\n")
	return files


def _matchesConfiguration(files: dict[Path, str]) -> bool:
	try:
		return all(
			not path.is_symlink() and path.read_text(encoding="utf-8") == content
			for path, content in files.items()
		)
	except (OSError, UnicodeError):
		return False


def _needsRefresh(dm: str, root: str) -> bool:
	"""Recognize an enabled but outdated generated configuration."""
	if dm == "sddm":
		return False
	try:
		if dm == "lightdm":
			if _isLightdmEnabled(root):
				return False
		elif _serviceEnabled(dm, root):
			return False
		return _matchesConfiguration(_legacyConfiguration(dm, root))
	except OSError:
		return False


def needsRefresh(root: str = "/") -> bool:
	"""Whether a detected greeter has a recognized older configuration."""
	return any(_needsRefresh(dm, root) for dm in detectDisplayManagers(root))


def _refreshLocal(root: str = "/") -> None:
	"""Refresh recognized older registrations without enabling disabled greeters."""
	if root == "/":
		_checkInstalledRuntime()
	dms = detectDisplayManagers(root)
	if "gdm" in dms and _nativeGdmEnabled(root) and _needsRefresh("gdm", root):
		raise LoginScreenError(
			"Disable the native GNOME login screen integration before refreshing experimental GDM sign-in."
		)
	for dm in dms:
		if not _needsRefresh(dm, root):
			continue
		if dm == "lightdm":
			command = _readerCommand(root)
			_writeFile(
				_rootPath(root, _GREETER_WRAPPER),
				_lightdmWrapper(command),
				mode=0o755,
			)
		else:
			path = Path(root, f"etc/systemd/user/linda-{dm}.service")
			_writeFile(str(path), _serviceFiles(dm, root)[path])


def refresh(root: str = "/") -> None:
	"""Refresh an existing generated sign-in configuration with authorization."""
	if root != "/" or os.geteuid() == 0:
		_refreshLocal(root)
	else:
		_runElevated(["refresh"])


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
    {command} --secure </dev/null &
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
	)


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
		if os.path.exists(wrapper) or os.path.exists(dmDropin):
			_writeFile(wrapper, _lightdmWrapper(None), mode=0o755)
		_removeFile(dmDropin)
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
		target = _serviceTarget(dm)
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


def _checkInstalledRuntime() -> None:
	"""Require an administrator-controlled Python and application before enabling the greeter."""
	app = Path(__file__).parent.parent
	paths = [Path(sys.executable), app / "linda.py", Path(__file__)]
	paths.extend(Path(entry) for entry in sys.path if os.path.exists(entry))
	if not all(_trustedPath(path) for path in paths):
		raise LoginScreenError(
			"Install Linda, its Python interpreter and its dependencies in administrator-owned directories.",
		)


def _nativeGdmEnabled(root: str) -> bool:
	"""Whether the upstream GNOME login integration is enabled."""
	return os.path.lexists(_rootPath(root, "etc/linda-gdm-enabled"))


def _applyLocalEnabled(enable: bool, root: str = "/") -> None:
	if enable and root == "/":
		_checkInstalledRuntime()
	dms = detectDisplayManagers(root)
	if not dms:
		raise LoginScreenError(
			"No supported display manager (LightDM, GDM, SDDM, or Plasma Login Manager) was detected."
		)
	if enable and "gdm" in dms and _nativeGdmEnabled(root):
		raise LoginScreenError(
			"Disable Start Linda at the GNOME login screen before enabling experimental GDM sign-in."
		)
	for dm in dms:
		if dm == "lightdm":
			_configureLightdm(enable, root)
		else:
			_configureService(dm, enable, root)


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
	"""Enable or disable Linda on the detected display manager's login screen."""
	if root != "/" or os.geteuid() == 0:
		_applyLocalEnabled(enable, root=root)
		return
	_runElevated(["enable" if enable else "disable"])


def _copySettingsFile(
	dirFd: int,
	name: str,
	destination: Path,
	owner: int,
	sections: set[str] | None,
) -> None:
	from configobj import ConfigObj, ConfigObjError

	# Check the opened file, not a path which could be swapped between stat and copy.
	fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dirFd)
	with os.fdopen(fd, "rb") as source:
		info = os.fstat(fd)
		if info.st_uid != owner or not stat.S_ISREG(info.st_mode):
			raise PermissionError("Only regular settings files owned by the requesting user can be copied.")
		destination.parent.mkdir(exist_ok=True)
		with destination.open("wb") as output:
			if sections is None:
				shutil.copyfileobj(source, output)
			else:
				try:
					settings = ConfigObj(source, encoding="UTF-8", interpolation=False)
					public = ConfigObj(encoding="UTF-8", interpolation=False, indent_type="\t")
					for key in ("schemaVersion", *settings.sections):
						if key in settings and (key == "schemaVersion" or key in sections):
							public[key] = settings[key].dict() if key in settings.sections else settings[key]
					public.write(output)
				except (ConfigObjError, UnicodeError) as error:
					raise LoginScreenError("Unable to read the saved settings.") from error
		destination.chmod(0o644)


def _copyAddonTree(sourceFd: int, destination: Path, owner: int) -> None:
	"""Copy an approved add-on without following links or preserving privileges."""
	if os.fstat(sourceFd).st_uid != owner:
		raise PermissionError("Add-on directories must belong to the requesting user.")
	destination.mkdir(mode=0o755)
	destination.chmod(0o755)
	for name in sorted(os.listdir(sourceFd)):
		info = os.stat(name, dir_fd=sourceFd, follow_symlinks=False)
		if info.st_uid != owner:
			raise PermissionError("Add-on files must belong to the requesting user.")
		if stat.S_ISDIR(info.st_mode):
			if name == "__pycache__":
				continue
			fd = os.open(
				name,
				os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
				dir_fd=sourceFd,
			)
			try:
				_copyAddonTree(fd, destination / name, owner)
			finally:
				os.close(fd)
		elif stat.S_ISREG(info.st_mode):
			fd = os.open(
				name,
				os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
				dir_fd=sourceFd,
			)
			with os.fdopen(fd, "rb") as source:
				info = os.fstat(fd)
				if info.st_uid != owner or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
					raise PermissionError("Unsafe add-on file.")
				if name.endswith((".pyc", ".pyo")):
					continue
				target = destination / name
				with target.open("xb") as output:
					shutil.copyfileobj(source, output)
				target.chmod(0o755 if info.st_mode & stat.S_IXUSR else 0o644)
		else:
			raise PermissionError("Links and special files are not permitted in copied add-ons.")


def _copySelectedAddons(
	configFd: int,
	stage: Path,
	owner: int,
	addonsToCopy: tuple[str, ...],
) -> None:
	"""Stage only explicitly selected, fully installed add-on directories."""
	if not addonsToCopy:
		return
	selected = set()
	for name in addonsToCopy:
		if (
			not name
			or name in (".", "..")
			or "/" in name
			or chr(92) in name
			or name.startswith(".")
			or name.casefold().endswith((".pendinginstall", ".delete"))
			or name.casefold() in selected
		):
			raise LoginScreenError("Invalid or duplicate add-on selection.")
		selected.add(name.casefold())
	addonsFd = os.open(
		"addons",
		os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
		dir_fd=configFd,
	)
	try:
		if os.fstat(addonsFd).st_uid != owner:
			raise PermissionError("Add-ons must belong to the requesting user.")
		destination = stage / "addons"
		destination.mkdir(mode=0o755)
		destination.chmod(0o755)
		for name in addonsToCopy:
			fd = os.open(
				name,
				os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
				dir_fd=addonsFd,
			)
			try:
				target = destination / name
				_copyAddonTree(fd, target, owner)
				if not (target / "manifest.ini").is_file():
					raise LoginScreenError("Selected add-on has no manifest.")
			finally:
				os.close(fd)
	finally:
		os.close(addonsFd)


def _copySelectedAddonState(
	configFd: int,
	stage: Path,
	owner: int,
	addonsToCopy: tuple[str, ...],
) -> None:
	"""Generate fresh JSON state containing only approved compatibility overrides."""
	import json

	if not addonsToCopy:
		return
	try:
		fd = os.open(
			"addonsState.json",
			os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
			dir_fd=configFd,
		)
	except FileNotFoundError:
		return
	with os.fdopen(fd, "rb") as source:
		info = os.fstat(fd)
		if info.st_uid != owner or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
			raise PermissionError("Unsafe add-on state file.")
		data = source.read(1024 * 1024 + 1)
	if len(data) > 1024 * 1024:
		raise LoginScreenError("Add-on state file is too large.")
	try:
		state = json.loads(data)
	except (ValueError, UnicodeError) as error:
		raise LoginScreenError("Invalid add-on state file.") from error
	if not isinstance(state, dict):
		raise LoginScreenError("Invalid add-on state file.")
	key = "overrideCompatibility"
	overrides = state.get(key, [])
	version = state.get("backCompatToAPIVersion", [2023, 1, 0])
	if (
		not isinstance(overrides, list)
		or not all(isinstance(name, str) for name in overrides)
		or not isinstance(version, list)
		or len(version) != 3
		or not all(type(number) is int and number >= 0 for number in version)
	):
		raise LoginScreenError("Invalid add-on compatibility state.")
	selected = {name.casefold() for name in addonsToCopy}
	result = {
		key: sorted({name.casefold() for name in overrides} & selected),
		"backCompatToAPIVersion": version,
	}
	target = stage / "addonsState.json"
	target.write_text(json.dumps(result), encoding="utf-8")
	target.chmod(0o644)


def copySystemConfig(
	fromPath: str,
	toPath: str | None = None,
	*,
	expectedOwnerUid: int | None = None,
	groups: tuple[str, ...] = COPY_GROUPS,
	addonsToCopy: tuple[str, ...] = (),
) -> None:
	"""Publish only the selected saved settings, restoring the previous copy on failure."""
	if set(groups).difference(COPY_GROUPS):
		raise LoginScreenError("Select valid settings to copy.")
	if not os.path.isabs(fromPath) or os.path.islink(fromPath) or not os.path.isdir(fromPath):
		raise LoginScreenError("Select an absolute configuration directory without a symlink.")
	if toPath is None:
		from linuxPlatform import xdg

		toPath = xdg.systemConfigDir()
	dest = Path(toPath)
	dest.parent.mkdir(parents=True, exist_ok=True)
	owner = expectedOwnerUid if expectedOwnerUid is not None else os.getuid()
	sections = {section for group in groups for section in _COPY_SECTIONS.get(group, ())}
	with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
		stage = Path(tmp, "new")
		stage.mkdir()
		stage.chmod(0o755)
		for folder, dirs, files, dirFd in os.fwalk(fromPath, follow_symlinks=False):
			if os.fstat(dirFd).st_uid != owner:
				raise PermissionError("Settings must belong to the requesting user.")
			relative = Path(folder).relative_to(fromPath)
			if not relative.parts:
				_copySelectedAddons(dirFd, stage, owner, addonsToCopy)
				_copySelectedAddonState(dirFd, stage, owner, addonsToCopy)
				dirs[:] = [
					d
					for d in dirs
					if (d == "profiles" and "profiles" in groups)
					or (d == "speechDicts" and "dictionaries" in groups)
				]
				_copySettingsFile(dirFd, "nvda.ini", stage / "nvda.ini", owner, sections)
				for group, name in (("keyboard", "gestures.ini"), ("profiles", "profileTriggers.ini")):
					if group in groups and name in files:
						_copySettingsFile(dirFd, name, stage / name, owner, None)
				continue
			dirs.clear()
			profile = relative.name == "profiles"
			for name in files:
				if name.endswith(".ini" if profile else ".dic") and not os.path.islink(
					os.path.join(folder, name)
				):
					_copySettingsFile(
						dirFd, name, stage / relative / name, owner, sections if profile else None
					)
		if not (stage / "nvda.ini").is_file():
			raise LoginScreenError("No saved configuration was found.")
		backup = Path(tmp, "previous")
		if dest.exists():
			os.replace(dest, backup)
		try:
			os.replace(stage, dest)
		except OSError:
			if backup.exists():
				os.replace(backup, dest)
			raise


def copyCurrentConfigToSystem(
	fromPath: str | None = None,
	*,
	groups: tuple[str, ...] = COPY_GROUPS,
	addonsToCopy: tuple[str, ...] = (),
) -> None:
	"""Copy the current user's saved settings to the login screen."""
	import NVDAState

	from linuxPlatform import xdg

	src = fromPath or NVDAState.WritePaths.configDir or xdg.userConfigDir()
	if os.geteuid() == 0:
		copySystemConfig(src, groups=groups, addonsToCopy=addonsToCopy)
		return
	_runElevated(["copy", src, *groups, "--addons", *addonsToCopy])


def _parseCopySelection(arguments: list[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
	"""Separate settings groups from explicitly selected add-on IDs."""
	if "--addons" not in arguments:
		return tuple(arguments) or COPY_GROUPS, ()
	if arguments.count("--addons") != 1:
		raise LoginScreenError("Invalid add-on selection.")
	index = arguments.index("--addons")
	return tuple(arguments[:index]), tuple(arguments[index + 1 :])


def main(arguments: list[str]) -> int:
	"""Entry point for ``linda --apply-login-screen <enable|disable|refresh|copy <dir>>``."""
	if not arguments:
		print("linda: missing --apply-login-screen action", file=sys.stderr)
		return 2
	action = arguments[0]
	try:
		if action == "enable" and len(arguments) == 1:
			_applyLocalEnabled(True)
		elif action == "disable" and len(arguments) == 1:
			_applyLocalEnabled(False)
		elif action == "refresh" and len(arguments) == 1:
			_refreshLocal()
		elif action == "copy" and len(arguments) >= 2:
			groups, addonsToCopy = _parseCopySelection(arguments[2:])
			pkexecUid = os.environ.get("PKEXEC_UID")
			expectedUid = int(pkexecUid) if pkexecUid and pkexecUid.isdigit() else None
			copySystemConfig(
				arguments[1],
				expectedOwnerUid=expectedUid,
				groups=groups,
				addonsToCopy=addonsToCopy,
			)
		else:
			print(f"linda: invalid --apply-login-screen arguments: {arguments}", file=sys.stderr)
			return 2
	except (LoginScreenError, PermissionError, OSError, ValueError) as e:
		print(f"linda: {e}", file=sys.stderr)
		return 1
	return 0
