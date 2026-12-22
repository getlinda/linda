"""Compositor-independent pointer observation on Wayland."""

import math
from dataclasses import dataclass
from threading import Event, Lock, Thread

from gi.repository import Gio, GLib

_SERVICE = "org.freedesktop.a11y.Manager"
_PATH = "/org/freedesktop/a11y/Manager"
_INTERFACE = "org.freedesktop.a11y.PointerLocator"
_QUERY_TIMEOUT_MS = 250


@dataclass(frozen=True)
class PointerSample:
	"""A pointer position associated with an application.

	These coordinates must not be treated as global screen coordinates.
	The target window and coordinate space require further validation.
	"""

	pid: int | None
	x: float
	y: float
	busName: str | None = None
	windowPath: str | None = None


def _isLocked() -> bool:
	from linuxPlatform import sessionLock

	return sessionLock.isLocked()


def decodePointer(reply) -> PointerSample | None:
	metadata, x, y = reply.unpack()
	pid = metadata.get("pid")
	busName = metadata.get("app-dbus-name")
	windowPath = metadata.get("toplevel-object-path")

	if pid is not None and (type(pid) is not int or pid <= 0):
		return None
	if not math.isfinite(x) or not math.isfinite(y):
		return None

	if busName is not None or windowPath is not None:
		if not isinstance(busName, str) or not Gio.dbus_is_name(busName):
			return None
		if not isinstance(windowPath, str) or not windowPath.startswith("/"):
			return None
	elif pid is None:
		return None

	return PointerSample(pid, x, y, busName, windowPath)


def queryPointer(bus, cancellable=None) -> PointerSample | None:
	"""Query the current pointer without activating a service or injecting input."""
	if _isLocked():
		return None

	try:
		reply = bus.call_sync(
			_SERVICE,
			_PATH,
			_INTERFACE,
			"QueryPointer",
			None,
			GLib.VariantType.new("(a{sv}dd)"),
			Gio.DBusCallFlags.NO_AUTO_START,
			_QUERY_TIMEOUT_MS,
			cancellable,
		)
	except GLib.Error:
		return None

	if _isLocked():
		return None

	return decodePointer(reply)


def resolveWindow(sample: PointerSample, client, applications):
	"""Resolve a sample to a window and window-relative coordinates.

	Without an explicit window identity, accept only an unambiguous
	visible window belonging to the reported process. Never assume
	that the active window is the window under the pointer.
	"""
	candidates = []
	for app in applications:
		if sample.busName is not None and app.busName != sample.busName:
			continue
		if client.isHung(app.busName):
			continue
		if sample.pid is not None and client.processID(app) != sample.pid:
			continue

		for window in client.children(app):
			if sample.windowPath is not None and (
				window.busName != sample.busName or window.path != sample.windowPath
			):
				continue
			if not {"visible", "showing"} <= client.states(window):
				continue
			candidates.append(window)

	if len(candidates) != 1:
		return None

	window = candidates[0]
	bounds = client.extents(window)
	if bounds is None:
		return None

	left, top, width, height = bounds
	if sample.windowPath is not None:
		x, y = sample.x, sample.y
	else:
		x, y = sample.x - left, sample.y - top

	if not (0 <= x < width and 0 <= y < height):
		return None

	return window, x, y


def hitTest(sample: PointerSample, client, applications):
	"""Find the accessible under a verified window-relative pointer."""
	resolved = resolveWindow(sample, client, applications)
	if resolved is None:
		return None

	window, x, y = resolved
	bounds = client.extents(window)
	if bounds is None:
		return None

	left, top, width, height = bounds
	if not (0 <= x < width and 0 <= y < height):
		return None

	# Convert into the coordinate space used by Linda's AT-SPI client.
	x, y = math.floor(left + x), math.floor(top + y)
	node = window
	visited = [node]

	for _ in range(64):
		child = client.accessibleAtPoint(node, x, y)
		if child is None or child == node:
			return node, x, y
		if child in visited:
			return None
		if client.topLevel(child) != window:
			return None
		if client.coordinateType(child) != client.coordinateType(window):
			return None
		if not {"visible", "showing"} <= client.states(child):
			return None
		visited.append(child)
		node = child

	return None


def objectAtSample(sample):
	"""Resolve an observed pointer position on Linda's main thread."""
	if sample is None or _isLocked():
		return None

	from logHandler import log

	from linuxPlatform.atspi import handler
	from linuxPlatform.atspi.client import NodeGone

	try:
		client = handler.client()
		result = hitTest(sample, client, handler.applications())
		if result is None or _isLocked():
			return None

		node, x, y = result
		obj = handler.getObject(node)
		while obj and obj.beTransparentToMouse:
			obj = obj.parent

		if obj is None or _isLocked():
			return None

		target = getattr(obj, "node", None)
		if target is None or client.topLevel(target) != client.topLevel(node):
			return None
		return obj, x, y
	except (GLib.Error, NodeGone):
		return None
	except Exception:  # noqa: BLE001
		log.debugWarning("Wayland pointer hit testing failed", exc_info=True)
		return None


def objectAtPointer():
	"""Resolve the current pointer on demand."""
	if _isLocked():
		return None

	try:
		bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
		return objectAtSample(queryPointer(bus))
	except GLib.Error:
		return None


class Watcher:
	"""Observe pointer movement without accessing AT-SPI off the main thread."""

	def __init__(self, notify):
		self._notify = notify
		self._stopping = Event()
		self._lock = Lock()
		self._cancel = Gio.Cancellable()
		self._previous = None
		self._pending = None
		self._baselineSeen = False
		self._thread = Thread(
			target=self._run,
			name="lindaWaylandPointerWatch",
			daemon=True,
		)

	def start(self):
		self._thread.start()

	def stop(self):
		self._stopping.set()
		self._cancel.cancel()
		self._thread.join(timeout=1.0)

	def _record(self, sample):
		"""Coalesce movement, establishing the first sample without speaking."""
		with self._lock:
			if not self._baselineSeen:
				self._baselineSeen = True
				self._previous = sample
				return
			if sample == self._previous:
				return

			self._previous = sample
			self._pending = sample

		if sample is not None:
			self._notify()

	def takeLatest(self) -> PointerSample | None:
		with self._lock:
			sample, self._pending = self._pending, None
			return sample

	def _run(self):
		service = "org.freedesktop.a11y.Manager"
		path = "/org/freedesktop/a11y/Manager"
		interface = "org.freedesktop.a11y.PointerLocator"

		context = GLib.MainContext.new()
		context.push_thread_default()
		subscriptions = []
		dirty = True
		reset = False

		def positionChanged(*args):
			nonlocal dirty
			dirty = True

		def ownerChanged(*args):
			nonlocal dirty, reset
			dirty = True
			reset = True

		def clear():
			with self._lock:
				self._pending = None
				self._previous = None
				self._baselineSeen = False

		try:
			bus = Gio.bus_get_sync(Gio.BusType.SESSION, self._cancel)
			subscriptions.append(
				bus.signal_subscribe(
					service,
					interface,
					"PointerPositionChanged",
					path,
					None,
					Gio.DBusSignalFlags.NONE,
					positionChanged,
				)
			)
			subscriptions.append(
				bus.signal_subscribe(
					"org.freedesktop.DBus",
					"org.freedesktop.DBus",
					"NameOwnerChanged",
					"/org/freedesktop/DBus",
					service,
					Gio.DBusSignalFlags.NONE,
					ownerChanged,
				)
			)

			wasLocked = False
			while not self._stopping.is_set():
				for _ in range(64):
					if not context.pending():
						break
					context.iteration(False)

				if _isLocked():
					clear()
					wasLocked = True
					self._stopping.wait(0.25)
					continue

				if wasLocked or reset:
					clear()
					dirty = True
					reset = False
					wasLocked = False

				if dirty:
					dirty = False
					sample = queryPointer(bus, self._cancel)
					if self._stopping.is_set():
						break
					if _isLocked():
						clear()
						wasLocked = True
					else:
						self._record(sample)

				# Coalesce motion notifications without repeatedly querying
				# the compositor while the pointer is stationary.
				self._stopping.wait(0.05)

		except GLib.Error:
			return
		finally:
			for subscription in subscriptions:
				bus.signal_unsubscribe(subscription)
			context.pop_thread_default()


def isAvailable() -> bool:
	"""Whether the compositor answers the portable pointer query."""
	if _isLocked():
		return False

	try:
		bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
		bus.call_sync(
			_SERVICE,
			_PATH,
			_INTERFACE,
			"QueryPointer",
			None,
			GLib.VariantType.new("(a{sv}dd)"),
			Gio.DBusCallFlags.NO_AUTO_START,
			_QUERY_TIMEOUT_MS,
			None,
		)
	except GLib.Error:
		return False

	return not _isLocked()


def windowRelativePosition(client, node, x, y):
	"""Return a verified position and dimensions within the node's window."""
	window = client.topLevel(node)
	if window is None:
		return None

	if client.coordinateType(node) != client.coordinateType(window):
		return None

	bounds = client.extents(window)
	if bounds is None:
		return None

	left, top, width, height = bounds
	x, y = x - left, y - top

	if not (0 <= x < width and 0 <= y < height):
		return None

	return x, y, width, height


def audioPosition(obj, x, y):
	"""Get window-relative coordinates for audio panning and pitch."""
	if _isLocked():
		return None

	from linuxPlatform.atspi import handler
	from linuxPlatform.atspi.client import NodeGone

	try:
		position = windowRelativePosition(handler.client(), obj.node, x, y)
	except (GLib.Error, NodeGone):
		return None

	return None if _isLocked() else position


def currentSample():
	"""Get a fresh pointer sample without accessing the accessibility tree."""
	if _isLocked():
		return None

	try:
		bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
		return queryPointer(bus)
	except GLib.Error:
		return None


@dataclass(frozen=True)
class WindowTarget:
	pid: int
	title: str
	width: int
	height: int
	x: float
	y: float


def crossWindowTarget(sample, client, applications, node, point=None):
	"""Identify a target in a different, unambiguous application window."""
	if sample.pid is None or sample.busName is not None or sample.windowPath is not None:
		return None

	applications = list(applications)
	window = client.topLevel(node)
	if window is None:
		return None

	if not {"visible", "showing"} <= client.states(window):
		return None
	if not {"visible", "showing"} <= client.states(node):
		return None

	pid = client.processID(window)
	if pid <= 0 or pid == sample.pid:
		return None

	apps = [app for app in applications if not client.isHung(app) and client.processID(app) == pid]
	if len(apps) != 1:
		return None

	windows = [
		candidate
		for candidate in client.children(apps[0])
		if {"visible", "showing"} <= client.states(candidate)
	]
	if len(windows) != 1 or windows[0] != window:
		return None

	bounds = client.extents(window)
	if not bounds or bounds[:2] != (0, 0):
		return None
	if bounds != client.windowExtents(window):
		return None
	if client.extents(node) != client.windowExtents(node):
		return None

	_, _, width, height = bounds
	if width <= 0 or height <= 0:
		return None

	title = client.name(window)
	if not title:
		return None

	# Reuse the portable hit-test and target verification logic.
	probe = PointerSample(pid, width / 2, height / 2)
	result = routePlan(probe, client, applications, node, point=point)
	if result is None:
		return None

	destination = result[0]
	return WindowTarget(pid, title, width, height, destination.x, destination.y)


def prepareCrossWindowMove(sample, target, cancelled):
	"""Try available optional geometry providers from the controller thread."""
	from linuxPlatform import kwinPointerGeometry

	geometry = kwinPointerGeometry.queryGeometry(
		sample.pid,
		target.pid,
		cancelled,
	)
	if geometry is None or cancelled():
		return None
	return kwinPointerGeometry.planMove(sample, target, geometry)


def routePlan(sample, client, applications, node, point=None):
	"""Plan a move to a visible object within the current pointer window."""
	applications = list(applications)
	resolved = resolveWindow(sample, client, applications)
	if resolved is None:
		return None

	window, _x, _y = resolved
	if client.topLevel(node) != window:
		return None
	if client.coordinateType(node) != client.coordinateType(window):
		return None
	if not {"visible", "showing"} <= client.states(node):
		return None

	windowBounds = client.extents(window)
	targetBounds = client.extents(node)
	if not windowBounds or not targetBounds:
		return None

	wx, wy, ww, wh = windowBounds
	tx, ty, tw, th = targetBounds

	# Use only the portion of the target inside the verified window.
	left = max(wx, tx)
	top = max(wy, ty)
	right = min(wx + ww, tx + tw)
	bottom = min(wy + wh, ty + th)
	if right <= left or bottom <= top:
		return None

	x = (left + right) // 2
	y = (top + bottom) // 2

	# Prefer a review position only when it lies inside the verified target.
	if point is not None:
		px, py = point
		if left <= px < right and top <= py < bottom:
			x, y = px, py

	# Preserve the coordinate space returned by the locator.
	if sample.windowPath is not None:
		x -= wx
		y -= wy

	destination = PointerSample(
		sample.pid,
		x,
		y,
		sample.busName,
		sample.windowPath,
	)

	# Ensure the destination belongs to the target or one of its descendants.
	result = hitTest(destination, client, applications)
	if result is None:
		return None

	current = result[0]
	for _ in range(64):
		if current == node:
			return destination, x - sample.x, y - sample.y
		current = client.parent(current)
		if current is None:
			return None

	return None
