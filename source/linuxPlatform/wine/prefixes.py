"""Universal Wine/Proton prefix discovery and Flatpak permission helpers."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import setup

_FLATPAK_RUNTIME_PERM = "xdg-run/linda:ro"
_STEAM_APP_ID_RE = re.compile(r"^\d+$")
_VDF_KV_RE = re.compile(r'^\s*"([^"]+)"\s+"([^"]*)"\s*$')


@dataclass(slots=True)
class DiscoveredWinePrefix:
	"""Metadata and status for a discovered Wine or Proton prefix."""

	path: Path
	name: str
	source: str
	arch: str
	flatpakAppId: str | None
	wineLoader: Path | None
	status: str
	isRunning: bool


def detectFlatpakAppId(prefix: Path) -> str | None:
	"""Return the Flatpak application ID owning *prefix*, or ``None`` if not under ``.var/app``."""
	resolved = Path(os.path.realpath(prefix))
	varApp = Path(os.path.realpath(Path.home() / ".var" / "app"))
	try:
		rel = resolved.relative_to(varApp)
	except ValueError:
		return None
	if not rel.parts:
		return None
	appId = rel.parts[0]
	if "." not in appId:
		return None
	return appId


def hasFlatpakRuntimePermission(appId: str) -> bool:
	"""Return True if *appId* already has ``xdg-run/linda`` filesystem access."""
	flatpakBin = shutil.which("flatpak")
	if not flatpakBin or not appId:
		return False
	try:
		res = subprocess.run(
			[flatpakBin, "override", "--user", "--show", appId],
			stdin=subprocess.DEVNULL,
			stdout=subprocess.PIPE,
			stderr=subprocess.DEVNULL,
			text=True,
			timeout=10.0,
			check=False,
		)
	except (OSError, subprocess.SubprocessError):
		return False
	if res.returncode != 0:
		return False
	for line in res.stdout.splitlines():
		if "xdg-run/linda" in line:
			return True
	return False


def ensureFlatpakPermissions(appId: str) -> bool:
	"""Grant ``xdg-run/linda:ro`` to *appId* via ``flatpak override --user``.

	Returns ``True`` if a new override was applied, ``False`` if it was already present.
	Raises ``FileNotFoundError`` or ``subprocess.CalledProcessError`` on failure.
	"""
	if hasFlatpakRuntimePermission(appId):
		return False
	flatpakBin = shutil.which("flatpak")
	if not flatpakBin:
		raise FileNotFoundError("flatpak command not found on PATH")
	subprocess.run(
		[flatpakBin, "override", "--user", f"--filesystem={_FLATPAK_RUNTIME_PERM}", appId],
		stdin=subprocess.DEVNULL,
		stdout=subprocess.DEVNULL,
		stderr=subprocess.PIPE,
		text=True,
		timeout=15.0,
		check=True,
	)
	return True


def _findWineserverPidsForPrefix(prefix: Path) -> list[int]:
	"""Find live ``wineserver`` PIDs serving *prefix* (including inside Flatpak sandboxes)."""
	try:
		st = os.stat(prefix)
	except OSError:
		return []
	targetPair = (st.st_dev, st.st_ino)
	resolvedStr = os.path.realpath(prefix)

	wineserverPids: set[int] = set()
	try:
		procEntries = os.listdir("/proc")
	except OSError:
		return []
	for name in procEntries:
		if not name.isdigit():
			continue
		pid = int(name)
		try:
			with open(f"/proc/{pid}/comm", "rb") as f:
				comm = f.read().strip().decode("utf-8", errors="replace").lower()
		except OSError:
			continue
		if not comm.startswith("wineserver"):
			continue
		wineserverPids.add(pid)
	if not wineserverPids:
		return []

	matched: set[int] = set()
	for pid in wineserverPids:
		try:
			rawEnv = Path(f"/proc/{pid}/environ").read_bytes()
		except OSError:
			rawEnv = b""
		if rawEnv:
			for item in rawEnv.split(b"\0"):
				if item.startswith(b"WINEPREFIX="):
					val = os.fsdecode(item[len(b"WINEPREFIX=") :])
					if val and os.path.realpath(os.path.expanduser(val)) == resolvedStr:
						matched.add(pid)
						break

	# Also check /proc/locks against prefix directory (dev, ino), which works across
	# Flatpak's private /tmp where lock files aren't visible on the host.
	try:
		locksRaw = Path("/proc/locks").read_text(encoding="utf-8", errors="replace")
	except OSError:
		locksRaw = ""
	if locksRaw:
		for line in locksRaw.splitlines():
			parts = line.split()
			if len(parts) < 6:
				continue
			try:
				pid = int(parts[4])
			except ValueError:
				continue
			if pid not in wineserverPids:
				continue
			devIno = parts[5].split(":")
			if len(devIno) != 3:
				continue
			try:
				maj = int(devIno[0], 16)
				minDev = int(devIno[1], 16)
				ino = int(devIno[2])
			except ValueError:
				continue
			dev = os.makedev(maj, minDev)
			if (dev, ino) == targetPair:
				matched.add(pid)

	return sorted(matched)


def isPrefixRunning(prefix: Path) -> bool:
	"""Return True if *prefix* currently has an active ``wineserver``."""
	resolved = Path(os.path.realpath(prefix))
	if setup._prefixHasLiveWineserver(resolved):
		return True
	return bool(_findWineserverPidsForPrefix(resolved))


def stopRunningPrefix(prefix: Path, *, timeout: float = 5.0) -> bool:
	"""Cleanly stop the active ``wineserver`` for *prefix*, waiting up to *timeout* seconds."""
	resolved = Path(os.path.realpath(prefix))
	pids = _findWineserverPidsForPrefix(resolved)
	for pid in pids:
		try:
			os.kill(pid, signal.SIGTERM)
		except OSError:
			pass

	deadline = time.monotonic() + max(0.2, timeout)
	while time.monotonic() < deadline:
		if not isPrefixRunning(resolved):
			return True
		time.sleep(0.1)

	# Force-kill lingering wineserver processes if SIGTERM did not finish in time.
	for pid in _findWineserverPidsForPrefix(resolved):
		try:
			os.kill(pid, signal.SIGKILL)
		except OSError:
			pass
	endDeadline = time.monotonic() + 1.0
	while time.monotonic() < endDeadline:
		if not isPrefixRunning(resolved):
			return True
		time.sleep(0.05)
	return not isPrefixRunning(resolved)


def computePrefixStatus(prefix: Path, arch: str, *, flatpakAppId: str | None = None, source: str = "") -> str:
	"""Return ``uninitialized``, ``auto_runtime``, ``not_configured``, ``needs_update``, or ``configured``."""
	if not (prefix / "system.reg").is_file():
		return "uninitialized"
	marker = setup.readSetupMarker(prefix)
	if not marker or not marker.get("servicesRegistered"):
		if flatpakAppId is None and source not in ("steam", "bottles-flatpak"):
			return "auto_runtime"
		return "not_configured"
	if setup._servicesNeedRegUpdate(prefix, arch):
		return "needs_update"
	return "configured"


def _parseBottleYml(ymlPath: Path) -> tuple[str | None, str | None, str | None]:
	name: str | None = None
	arch: str | None = None
	runner: str | None = None
	try:
		for line in ymlPath.read_text(encoding="utf-8", errors="replace").splitlines():
			if line.startswith((" ", "\t", "-")):
				continue
			if ":" not in line:
				continue
			key, val = line.split(":", 1)
			key = key.strip()
			val = val.strip().strip("'\"")
			if not val:
				continue
			if key == "Name":
				name = val
			elif key == "Arch":
				arch = val.lower()
			elif key == "Runner":
				runner = val
	except OSError:
		pass
	return name, arch, runner


def _parseSimpleVdfValues(vdfPath: Path, targetKeys: set[str]) -> dict[str, str]:
	results: dict[str, str] = {}
	try:
		for line in vdfPath.read_text(encoding="utf-8", errors="replace").splitlines():
			m = _VDF_KV_RE.match(line)
			if m and m.group(1) in targetKeys:
				results[m.group(1)] = m.group(2)
	except OSError:
		pass
	return results


def _steamLibraryDirs(home: Path) -> list[Path]:
	libs: list[Path] = []
	seen: set[str] = set()
	steamRoots = (
		home / ".local" / "share" / "Steam",
		home / ".steam" / "steam",
		home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
	)
	for root in steamRoots:
		if not root.is_dir():
			continue
		realRoot = os.path.realpath(root)
		if realRoot not in seen:
			seen.add(realRoot)
			libs.append(Path(realRoot))
		vdf = root / "steamapps" / "libraryfolders.vdf"
		if vdf.is_file():
			try:
				for line in vdf.read_text(encoding="utf-8", errors="replace").splitlines():
					m = _VDF_KV_RE.match(line)
					if m and m.group(1) == "path" and m.group(2):
						libPath = Path(m.group(2))
						if libPath.is_dir():
							realLib = os.path.realpath(libPath)
							if realLib not in seen:
								seen.add(realLib)
								libs.append(Path(realLib))
			except OSError:
				pass
	return libs


def _looksLikePrefix(path: Path) -> bool:
	return (path / "system.reg").is_file() or (path / "drive_c").is_dir()


def scanKnownPrefixes() -> list[DiscoveredWinePrefix]:
	"""Discover Wine/Proton/Bottles/Lutris/Heroic prefixes on the current user's system."""
	home = Path.home()
	found: dict[str, DiscoveredWinePrefix] = {}

	def _add(
		path: Path,
		*,
		name: str,
		source: str,
		wineLoader: Path | None = None,
		hintedArch: str | None = None,
	) -> None:
		if not path.is_dir() or not _looksLikePrefix(path):
			return
		real = os.path.realpath(path)
		if real in found:
			return
		resolved = Path(real)
		arch = hintedArch if hintedArch in ("win32", "win64") else setup.detectPrefixArch(resolved)
		flatpakId = detectFlatpakAppId(resolved)
		status = computePrefixStatus(resolved, arch, flatpakAppId=flatpakId, source=source)
		running = isPrefixRunning(resolved)
		found[real] = DiscoveredWinePrefix(
			path=resolved,
			name=name,
			source=source,
			arch=arch,
			flatpakAppId=flatpakId,
			wineLoader=wineLoader,
			status=status,
			isRunning=running,
		)

	# 1. Bottles (Flatpak & native)
	bottlesRoots = [
		(home / ".var" / "app" / "com.usebottles.bottles" / "data" / "bottles", "bottles-flatpak"),
		(home / ".local" / "share" / "bottles", "bottles"),
	]
	for bRoot, sourceName in bottlesRoots:
		bottlesDir = bRoot / "bottles"
		if not bottlesDir.is_dir():
			continue
		try:
			entries = sorted(bottlesDir.iterdir(), key=lambda p: p.name.lower())
		except OSError:
			continue
		for entry in entries:
			if not entry.is_dir():
				continue
			bName, bArch, bRunner = _parseBottleYml(entry / "bottle.yml")
			loaderPath: Path | None = None
			if bRunner:
				cand = bRoot / "runners" / bRunner / "bin" / "wine"
				if cand.is_file():
					loaderPath = cand
			_add(
				entry,
				name=bName or entry.name,
				source=sourceName,
				wineLoader=loaderPath,
				hintedArch=bArch,
			)

	# 2. Steam / Proton
	for libDir in _steamLibraryDirs(home):
		steamApps = libDir / "steamapps"
		compatData = steamApps / "compatdata"
		if not compatData.is_dir():
			continue
		try:
			appDirs = sorted(compatData.iterdir(), key=lambda p: p.name)
		except OSError:
			continue
		for appDir in appDirs:
			if not appDir.is_dir() or not _STEAM_APP_ID_RE.match(appDir.name):
				continue
			pfx = appDir / "pfx"
			if not pfx.is_dir():
				continue
			manifest = steamApps / f"appmanifest_{appDir.name}.acf"
			gameName = f"App {appDir.name}"
			if manifest.is_file():
				kv = _parseSimpleVdfValues(manifest, {"name"})
				if kv.get("name"):
					gameName = kv["name"]
			_add(pfx, name=gameName, source="steam")

	# 3. Lutris
	lutrisGamesDir = home / ".local" / "share" / "lutris" / "games"
	if lutrisGamesDir.is_dir():
		try:
			ymls = sorted(lutrisGamesDir.glob("*.yml"), key=lambda p: p.name.lower())
		except OSError:
			ymls = []
		for yml in ymls:
			try:
				text = yml.read_text(encoding="utf-8", errors="replace")
			except OSError:
				continue
			gameName = yml.stem
			prefixStr: str | None = None
			for line in text.splitlines():
				stripped = line.strip()
				if stripped.startswith("name:") and ":" in stripped:
					gameName = stripped.split(":", 1)[1].strip().strip("'\"") or gameName
				elif stripped.startswith("prefix:") and ":" in stripped:
					prefixStr = stripped.split(":", 1)[1].strip().strip("'\"")
			if prefixStr:
				_add(Path(os.path.expanduser(prefixStr)), name=gameName, source="lutris")

	# 4. Heroic
	heroicCfgDir = home / ".config" / "heroic" / "GamesConfig"
	if heroicCfgDir.is_dir():
		try:
			cfgs = sorted(heroicCfgDir.glob("*.json"), key=lambda p: p.name.lower())
		except OSError:
			cfgs = []
		for cfgFile in cfgs:
			try:
				data = json.loads(cfgFile.read_text(encoding="utf-8"))
			except (OSError, ValueError):
				continue
			if not isinstance(data, dict):
				continue
			for key, val in data.items():
				if isinstance(val, dict) and isinstance(val.get("winePrefix"), str) and val["winePrefix"]:
					pfxPath = Path(os.path.expanduser(val["winePrefix"]))
					_add(pfxPath, name=pfxPath.name or str(key), source="heroic")
	heroicPfxDir = home / "Games" / "Heroic" / "Prefixes"
	if heroicPfxDir.is_dir():
		try:
			for sub in sorted(heroicPfxDir.iterdir(), key=lambda p: p.name.lower()):
				if sub.is_dir():
					_add(sub, name=sub.name, source="heroic")
		except OSError:
			pass

	# 5. Standard WINEPREFIX / ~/.wine / already-registered prefixes
	if envPrefix := os.environ.get("WINEPREFIX", "").strip():
		p = Path(os.path.expanduser(envPrefix))
		_add(p, name=p.name or "WINEPREFIX", source="wine")
	defaultWine = home / ".wine"
	if defaultWine.is_dir():
		_add(defaultWine, name="Default (.wine)", source="wine")
	for regStr in setup._loadRegisteredPrefixes():
		p = Path(regStr)
		_add(p, name=p.name or regStr, source="registered")

	sourceOrder = {
		"bottles-flatpak": 0,
		"bottles": 1,
		"steam": 2,
		"lutris": 3,
		"heroic": 4,
		"wine": 5,
		"registered": 6,
	}
	return sorted(found.values(), key=lambda d: (sourceOrder.get(d.source, 99), d.name.lower()))
