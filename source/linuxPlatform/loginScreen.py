"""Cross-distro login screen registration and secure system configuration for Linda.

Supports LightDM (GTK Greeter and Slick Greeter), GDM (via dconf), and SDDM (via Qt accessibility
drop-in), and securely copies the current user's configuration to the system-wide greeter
configuration directory without symlinks, add-ons, scratchpad code, or executables.
"""

import configparser
import os
import shutil
import stat
import subprocess
import sys

from linuxPlatform import launcher, xdg
from logHandler import log

#: CLI option handled before startup for elevated login-screen changes via pkexec.
APPLY_OPTION = "--apply-login-screen"

_LIGHTDM_CONF_DROPIN = "etc/lightdm/lightdm.conf.d/50-linda.conf"
_LIGHTDM_GTK_DROPIN = "etc/lightdm/lightdm-gtk-greeter.conf.d/50-linda.conf"
_LIGHTDM_SLICK_CONF = "etc/lightdm/slick-greeter.conf"
_GREETER_WRAPPER = "etc/linda/greeter-wrapper"
_GREETER_ORCA_SHIM = "etc/linda/greeter-bin/orca"
_GDM_DCONF_PROFILE = "etc/dconf/profile/gdm"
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


def _readerCommand() -> str:
	try:
		return launcher.lastingCommand()
	except launcher.NoLastingCommand:
		return launcher.LAUNCHER_NAME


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

	if os.path.isdir(_rootPath(root, "etc/lightdm")):
		_add("lightdm")
	if os.path.isdir(_rootPath(root, "etc/gdm")) or os.path.isdir(_rootPath(root, "etc/gdm3")):
		_add("gdm")
	if os.path.isdir(_rootPath(root, "etc/sddm.conf.d")) or os.path.isfile(_rootPath(root, "etc/sddm.conf")):
		_add("sddm")

	return detected


def _isLightdmGtkEnabled(root: str) -> bool:
	dropin = _rootPath(root, _LIGHTDM_GTK_DROPIN)
	if not os.path.isfile(dropin):
		return False
	parser = configparser.ConfigParser()
	try:
		parser.read(dropin, encoding="utf-8")
		reader = parser.get("greeter", "reader", fallback="")
		states = parser.get("greeter", "a11y-states", fallback="")
		return "linda" in reader and "+reader" in states
	except (OSError, configparser.Error):
		return False


def _isLightdmSlickEnabled(root: str) -> bool:
	conf = _rootPath(root, _LIGHTDM_SLICK_CONF)
	if not os.path.isfile(conf):
		return False
	parser = configparser.ConfigParser()
	try:
		parser.read(conf, encoding="utf-8")
		return parser.getboolean("Greeter", "screen-reader", fallback=False)
	except (OSError, configparser.Error, ValueError):
		return False


def _isGdmEnabled(root: str) -> bool:
	dropin = _rootPath(root, _GDM_DCONF_DROPIN)
	if not os.path.isfile(dropin):
		return False
	try:
		with open(dropin, encoding="utf-8") as handle:
			return "screen-reader-enabled=true" in handle.read()
	except OSError:
		return False


def _isSddmEnabled(root: str) -> bool:
	return os.path.isfile(_rootPath(root, _SDDM_DROPIN))


def isEnabled(root: str = "/") -> bool:
	"""Whether Linda is configured to start or expose accessibility on the detected login screen."""
	dms = detectDisplayManagers(root)
	if not dms:
		return False
	for dm in dms:
		if dm == "lightdm" and (_isLightdmGtkEnabled(root) or _isLightdmSlickEnabled(root)):
			return True
		if dm == "gdm" and _isGdmEnabled(root):
			return True
		if dm == "sddm" and _isSddmEnabled(root):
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


def _configureLightdm(enable: bool, root: str) -> None:
	gtkDropin = _rootPath(root, _LIGHTDM_GTK_DROPIN)
	dmDropin = _rootPath(root, _LIGHTDM_CONF_DROPIN)
	wrapper = _rootPath(root, _GREETER_WRAPPER)
	orcaShim = _rootPath(root, _GREETER_ORCA_SHIM)
	if enable:
		cmd = _readerCommand()
		_writeFile(gtkDropin, f"[greeter]\nreader={cmd}\na11y-states=+reader\n")
		_writeFile(orcaShim, f'#!/bin/sh\nexec "{cmd}"\n', mode=0o755)
		_writeFile(
			wrapper,
			"#!/bin/sh\n"
			'PATH="/etc/linda/greeter-bin:$PATH"\n'
			"export PATH\n"
			"if [ -x /usr/lib/lightdm/lightdm-greeter-session ]; then\n"
			'    exec /usr/lib/lightdm/lightdm-greeter-session "$@"\n'
			"fi\n"
			'exec "$@"\n',
			mode=0o755,
		)
		_writeFile(dmDropin, "[Seat:*]\ngreeter-wrapper=/etc/linda/greeter-wrapper\n")
	else:
		_removeFile(gtkDropin)
		_removeFile(dmDropin)
		_removeFile(wrapper)
		_removeFile(orcaShim)

	slickConf = _rootPath(root, _LIGHTDM_SLICK_CONF)
	if os.path.isfile(slickConf):
		parser = configparser.ConfigParser()
		parser.read(slickConf, encoding="utf-8")
		if enable:
			if not parser.has_section("Greeter"):
				parser.add_section("Greeter")
			parser.set("Greeter", "screen-reader", "true")
		elif parser.has_section("Greeter") and parser.has_option("Greeter", "screen-reader"):
			parser.remove_option("Greeter", "screen-reader")
		os.makedirs(os.path.dirname(slickConf), mode=0o755, exist_ok=True)
		tmpPath = f"{slickConf}.tmp.{os.getpid()}"
		with open(tmpPath, "w", encoding="utf-8") as handle:
			parser.write(handle)
		os.chmod(tmpPath, 0o644)
		os.replace(tmpPath, slickConf)


def _configureGdm(enable: bool, root: str) -> None:
	profilePath = _rootPath(root, _GDM_DCONF_PROFILE)
	dropinPath = _rootPath(root, _GDM_DCONF_DROPIN)
	if enable:
		if not os.path.isfile(profilePath):
			_writeFile(profilePath, "user-db:user\nsystem-db:gdm\nfile-db:/usr/share/gdm/greeter-dconf-defaults\n")
		_writeFile(
			dropinPath,
			"[org/gnome/desktop/a11y/applications]\nscreen-reader-enabled=true\n",
		)
	else:
		_removeFile(dropinPath)

	if root == "/" and shutil.which("dconf"):
		subprocess.run(["dconf", "update"], check=False, capture_output=True)


def _configureSddm(enable: bool, root: str) -> None:
	dropin = _rootPath(root, _SDDM_DROPIN)
	if enable:
		_writeFile(
			dropin,
			"[General]\nGreeterEnvironment=QT_ACCESSIBILITY=1,QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1\n",
		)
	else:
		_removeFile(dropin)


def _applyLocalEnabled(enable: bool, root: str = "/") -> None:
	dms = detectDisplayManagers(root)
	if not dms:
		raise LoginScreenError("No supported display manager (LightDM, GDM, or SDDM) was detected.")
	for dm in dms:
		if dm == "lightdm":
			_configureLightdm(enable, root)
		elif dm == "gdm":
			_configureGdm(enable, root)
		elif dm == "sddm":
			_configureSddm(enable, root)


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

	destRoot = toPath or xdg.systemConfigDir()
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
					log.debug("Skipped symlink while copying systemConfig: %s", srcFile)
					continue
				if os.path.splitext(filename)[1].lower() in _EXCLUDED_EXTENSIONS:
					log.debug("Skipped excluded file while copying systemConfig: %s", srcFile)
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
