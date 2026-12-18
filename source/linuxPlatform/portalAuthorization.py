"""Private storage for desktop portal restore tokens."""

import os
import stat
import tempfile
from pathlib import Path

_MAX_TOKEN_BYTES = 16384
_PURPOSES = frozenset(("screenCast", "remoteDesktop"))


def _tokenPath(configDir, purpose):
	if purpose not in _PURPOSES:
		raise ValueError("Unknown portal authorization purpose")
	return Path(configDir) / "portalAuthorization" / purpose


def loadToken(configDir, purpose):
	"""Read a previously granted authorization without logging its contents."""
	path = _tokenPath(configDir, purpose)

	try:
		fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
	except FileNotFoundError:
		return None

	with os.fdopen(fd, "rb") as stream:
		info = os.fstat(stream.fileno())
		if (
			not stat.S_ISREG(info.st_mode)
			or info.st_uid != os.getuid()
			or info.st_mode & 0o077
			or info.st_size > _MAX_TOKEN_BYTES
		):
			raise RuntimeError("Invalid portal authorization file")

		data = stream.read(_MAX_TOKEN_BYTES + 1)

	if len(data) > _MAX_TOKEN_BYTES:
		raise RuntimeError("Portal authorization token too large")

	return data.decode("utf-8") or None


def saveToken(configDir, purpose, token):
	"""Atomically replace a restore token with its newly issued replacement."""
	path = _tokenPath(configDir, purpose)

	if not isinstance(token, str) or not token:
		raise ValueError("Invalid portal authorization token")

	data = token.encode("utf-8")
	if len(data) > _MAX_TOKEN_BYTES:
		raise ValueError("Portal authorization token too large")

	path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
	info = path.parent.lstat()

	if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
		raise RuntimeError("Invalid portal authorization directory")

	fd, temporary = tempfile.mkstemp(
		prefix=".authorization-",
		dir=path.parent,
	)

	try:
		with os.fdopen(fd, "wb") as stream:
			stream.write(data)
			stream.flush()
			os.fsync(stream.fileno())

		os.replace(temporary, path)
	finally:
		Path(temporary).unlink(missing_ok=True)


def clearToken(configDir, purpose):
	"""Forget locally stored authorization without revoking portal permission."""
	_tokenPath(configDir, purpose).unlink(missing_ok=True)
