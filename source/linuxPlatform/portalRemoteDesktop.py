"""User-authorized Wayland pointer synthesis through the desktop portal."""

import math
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Event, Lock, Thread

from gi.repository import GLib

from linuxPlatform import sessionLock, waylandPointer
from linuxPlatform.portalScreenCast import CaptureAuthorizationError, ScreenCastSession

_REMOTE_DESKTOP = "org.freedesktop.portal.RemoteDesktop"
_POINTER = 2

BTN_LEFT = 0x110
BTN_RIGHT = 0x111


class RemoteDesktopSession(ScreenCastSession):
	"""A non-persistent session requesting only pointer access."""

	authorized = False

	def _checkUnlocked(self):
		if sessionLock.isLocked():
			raise RuntimeError("Pointer synthesis unavailable while locked")
		if self.cancelled is not None and self.cancelled.is_set():
			raise RuntimeError("Pointer synthesis cancelled")

	def _checkPointer(self):
		self._checkUnlocked()
		if not self.authorized or self.session is None:
			raise RuntimeError("Pointer access has not been authorized")

	def start(self):
		self._checkUnlocked()
		if self.session is not None:
			raise RuntimeError("Pointer session already started")

		try:
			result = self._request(
				"CreateSession",
				"(a{sv})",
				(),
				{"session_handle_token": GLib.Variant("s", "linda_" + uuid.uuid4().hex)},
				interface=_REMOTE_DESKTOP,
			)
			handle = result["session_handle"]
			if not isinstance(handle, str) or not handle.startswith(
				"/org/freedesktop/portal/desktop/session/"
			):
				raise RuntimeError("Invalid Remote Desktop session handle")
			self.session = handle

			self._request(
				"SelectDevices",
				"(oa{sv})",
				(self.session,),
				{"types": GLib.Variant("u", _POINTER)},
				interface=_REMOTE_DESKTOP,
			)

			result = self._request(
				"Start",
				"(osa{sv})",
				(self.session, ""),
				{},
				interface=_REMOTE_DESKTOP,
			)

			self._checkUnlocked()
			if result.get("devices") != _POINTER:
				raise RuntimeError("Pointer-only access was not granted")

			self.authorized = True
		except BaseException:
			self.close()
			raise

	def moveRelative(self, dx, dy):
		self._checkPointer()
		if not math.isfinite(dx) or not math.isfinite(dy):
			raise ValueError("Invalid pointer displacement")

		self._call(
			_REMOTE_DESKTOP,
			"NotifyPointerMotion",
			GLib.Variant("(oa{sv}dd)", (self.session, {}, dx, dy)),
			None,
		)

	def click(self, button):
		self._checkPointer()
		if button not in (BTN_LEFT, BTN_RIGHT):
			raise ValueError("Unsupported pointer button")

		try:
			self._call(
				_REMOTE_DESKTOP,
				"NotifyPointerButton",
				GLib.Variant("(oa{sv}iu)", (self.session, {}, button, 1)),
				None,
			)
		finally:
			# Release even if the press failed, cancellation occurred,
			# or the session became locked after pressing the button.
			self._call(
				_REMOTE_DESKTOP,
				"NotifyPointerButton",
				GLib.Variant("(oa{sv}iu)", (self.session, {}, button, 0)),
				None,
			)

	def close(self):
		self.authorized = False
		super().close()


@dataclass(frozen=True)
class ClickRequest:
	expected: waylandPointer.PointerSample
	button: int


@dataclass(frozen=True)
class MoveRequest:
	expected: waylandPointer.PointerSample
	destination: waylandPointer.PointerSample
	dx: float
	dy: float


@dataclass(frozen=True)
class DeferredMoveRequest:
	expected: waylandPointer.PointerSample
	prepare: Callable[
		[Callable[[], bool]],
		tuple[waylandPointer.PointerSample, float, float] | None,
	]


def _matches(actual, expected, tolerance=0):
	return (
		actual is not None
		and actual.pid == expected.pid
		and actual.busName == expected.busName
		and actual.windowPath == expected.windowPath
		and abs(actual.x - expected.x) <= tolerance
		and abs(actual.y - expected.y) <= tolerance
	)


class Controller:
	"""Authorize and execute pointer requests outside Linda's main thread."""

	def __init__(self, notify, *, idleTimeout=60.0, sessionFactory=RemoteDesktopSession):
		self._notify = notify
		self._idleTimeout = idleTimeout
		self._sessionFactory = sessionFactory
		self._cancelled = Event()
		self._lock = Lock()
		self._requests = Queue(maxsize=1)
		self._state = "authorizing"
		self._thread = Thread(
			target=self._run,
			name="lindaPortalPointer",
			daemon=True,
		)

	@property
	def state(self):
		with self._lock:
			return self._state

	def _setState(self, state):
		with self._lock:
			self._state = state

	def start(self):
		self._thread.start()

	def cancel(self):
		self._cancelled.set()

	def stop(self):
		self.cancel()
		self._thread.join(timeout=1.0)

	def submit(self, request: ClickRequest | MoveRequest | DeferredMoveRequest) -> bool:
		with self._lock:
			if self._state != "ready" or self._cancelled.is_set() or sessionLock.isLocked():
				return False
			self._state = "busy"
			self._requests.put_nowait(request)
			return True

	def _execute(self, session, request):
		if self._cancelled.is_set() or sessionLock.isLocked():
			return "cancelled"

		actual = waylandPointer.queryPointer(session.bus)
		if not _matches(actual, request.expected):
			return "stale"

		if self._cancelled.is_set() or sessionLock.isLocked():
			return "cancelled"

		if isinstance(request, ClickRequest):
			session.click(request.button)
			return "clicked"

		if isinstance(request, DeferredMoveRequest):
			result = request.prepare(self._cancelled.is_set)
			if self._cancelled.is_set() or sessionLock.isLocked():
				return "cancelled"
			if result is None:
				return "unavailable"

			# Geometry lookup may take time. Never use a stale starting point.
			actual = waylandPointer.queryPointer(session.bus)
			if not _matches(actual, request.expected):
				return "stale"

			destination, dx, dy = result
			request = MoveRequest(request.expected, destination, dx, dy)

		if self._cancelled.is_set() or sessionLock.isLocked():
			return "cancelled"

		session.moveRelative(request.dx, request.dy)

		# Allow the compositor to process the motion before checking it.
		deadline = time.monotonic() + 0.5

		while time.monotonic() < deadline:
			if self._cancelled.wait(0.03) or sessionLock.isLocked():
				return "cancelled"

			actual = waylandPointer.queryPointer(session.bus)
			if _matches(actual, request.destination, tolerance=2):
				return "moved"

		return "unverified"

	def _run(self):
		try:
			with self._sessionFactory(self._cancelled) as session:
				session.start()

				if self._cancelled.is_set() or sessionLock.isLocked():
					return

				self._setState("ready")
				self._notify("authorized")
				deadline = time.monotonic() + self._idleTimeout

				while not self._cancelled.is_set() and not sessionLock.isLocked():
					remaining = deadline - time.monotonic()
					if remaining <= 0:
						return

					try:
						request = self._requests.get(timeout=min(0.1, remaining))
					except Empty:
						continue

					status = self._execute(session, request)
					if self._cancelled.is_set() or sessionLock.isLocked():
						return

					self._setState("ready")
					self._notify(status)
					deadline = time.monotonic() + self._idleTimeout

		except CaptureAuthorizationError:
			if not self._cancelled.is_set() and not sessionLock.isLocked():
				self._notify("denied")
		except Exception:  # noqa: BLE001
			if not self._cancelled.is_set() and not sessionLock.isLocked():
				self._notify("failed")
		finally:
			self._setState("closed")
