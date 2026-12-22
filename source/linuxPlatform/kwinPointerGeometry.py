"""Optional KWin geometry lookup for cross-window accessibility routing.

Input synthesis remains the responsibility of the RemoteDesktop portal.
"""

import json
import math
import tempfile
import time
import uuid
from pathlib import Path

from gi.repository import Gio, GLib

from linuxPlatform import sessionLock
from linuxPlatform.waylandPointer import PointerSample, WindowTarget


def _numbers(value, count):
	if not isinstance(value, (list, tuple)) or len(value) != count:
		return None
	if not all(type(n) in (int, float) and math.isfinite(n) for n in value):
		return None
	return tuple(value)


def _rect(value):
	rect = _numbers(value, 4)
	if rect is None or rect[2] <= 0 or rect[3] <= 0:
		return None
	return rect


def _visible(window):
	return (
		isinstance(window, dict)
		and window.get("hidden") is False
		and window.get("minimized") is False
		and isinstance(window.get("id"), str)
		and bool(window["id"])
	)


def planMove(sample, target: WindowTarget, geometry):
	"""Translate verified surface coordinates into relative pointer motion."""
	if (
		sample.pid is None
		or sample.busName is not None
		or sample.windowPath is not None
		or not isinstance(geometry, dict)
		or not target.title
	):
		return None

	cursor = _numbers(geometry.get("cursor"), 2)
	windows = geometry.get("windows")
	if cursor is None or not isinstance(windows, list) or len(windows) > 64:
		return None

	if not _numbers((sample.x, sample.y, target.x, target.y), 4):
		return None

	sources = []
	targets = []

	for window in windows:
		if not _visible(window):
			continue
		buffer = _rect(window.get("buffer"))
		if buffer is None:
			continue
		x, y, width, height = buffer

		if (
			window.get("pid") == sample.pid
			and 0 <= sample.x < width
			and 0 <= sample.y < height
			and abs(cursor[0] - (x + sample.x)) <= 1
			and abs(cursor[1] - (y + sample.y)) <= 1
		):
			sources.append(buffer)

		if (
			window.get("pid") == target.pid
			and window.get("caption") == target.title
			and window.get("active") is True
			and window.get("desktop") is False
			and _rect(window.get("client")) == buffer
			and abs(width - target.width) <= 1
			and abs(height - target.height) <= 1
			and 0 <= target.x < width
			and 0 <= target.y < height
		):
			targets.append(buffer)

	if len(sources) != 1 or len(targets) != 1:
		return None

	source = sources[0]
	dest = targets[0]

	dx = dest[0] + target.x - (source[0] + sample.x)
	dy = dest[1] + target.y - (source[1] + sample.y)

	return PointerSample(target.pid, target.x, target.y), dx, dy


def queryGeometry(sourcePid, targetPid, cancelled=lambda: False):
	"""Read geometry using a short-lived KWin script, without changing windows."""
	if sessionLock.isLocked() or cancelled():
		return None

	context = GLib.MainContext.new()
	context.push_thread_default()

	token = uuid.uuid4().hex
	name = "linda-pointer-geometry-" + token
	reportPath = "/org/getlinda/PointerGeometry/" + token
	bus = None
	owner = None
	registration = None
	attempted = False
	results = []

	def call(service, path, iface, method, params=None):
		return bus.call_sync(
			service,
			path,
			iface,
			method,
			params,
			None,
			Gio.DBusCallFlags.NO_AUTO_START,
			750,
			None,
		).unpack()

	def getOwner(service):
		return call(
			"org.freedesktop.DBus",
			"/org/freedesktop/DBus",
			"org.freedesktop.DBus",
			"GetNameOwner",
			GLib.Variant("(s)", (service,)),
		)[0]

	try:
		bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
		owner = getOwner("org.kde.KWin")

		# Only use this adapter when KWin itself supplies the locator.
		if owner != getOwner("org.freedesktop.a11y.Manager"):
			return None

		xml = """
		<node>
		  <interface name="org.getlinda.PointerGeometry">
		    <method name="Report">
		      <arg type="s" direction="in"/>
		    </method>
		  </interface>
		</node>
		"""
		info = Gio.DBusNodeInfo.new_for_xml(xml)

		def report(connection, sender, path, iface, method, params, invocation):
			payload = params.unpack()[0]
			if sender != owner or len(payload) > 65536:
				invocation.return_dbus_error(
					"org.getlinda.PointerGeometry.InvalidReport",
					"Invalid geometry report",
				)
				return
			try:
				results.append(json.loads(payload))
			except ValueError:
				invocation.return_dbus_error(
					"org.getlinda.PointerGeometry.InvalidReport",
					"Invalid geometry data",
				)
				return
			invocation.return_value(GLib.Variant("()", ()))

		registration = bus.register_object(
			reportPath,
			info.interfaces[0],
			report,
			None,
			None,
		)

		script = """
function rect(r) {
    return r ? [r.x, r.y, r.width, r.height] : null;
}

let cursor = workspace.cursorPos;
let active = workspace.activeWindow;
let windows = [];

for (let w of workspace.windowList()) {
    if (w.pid !== @SOURCE@ && w.pid !== @TARGET@)
        continue;
    windows.push({
        pid: w.pid,
        caption: w.caption,
        id: String(w.internalId),
        active: w === active,
        minimized: w.minimized,
        hidden: w.hidden,
        desktop: w.desktopWindow,
        client: rect(w.clientGeometry),
        buffer: rect(w.bufferGeometry)
    });
}

callDBus(
    @DEST@,
    @PATH@,
    "org.getlinda.PointerGeometry",
    "Report",
    JSON.stringify({
        cursor: [cursor.x, cursor.y],
        windows: windows
    })
);
"""
		script = script.replace("@SOURCE@", str(int(sourcePid)))
		script = script.replace("@TARGET@", str(int(targetPid)))
		script = script.replace("@DEST@", json.dumps(bus.get_unique_name()))
		script = script.replace("@PATH@", json.dumps(reportPath))

		with tempfile.TemporaryDirectory(prefix="linda-pointer-") as directory:
			path = Path(directory) / "geometry.js"
			path.write_text(script)
			attempted = True

			scriptId = call(
				owner,
				"/Scripting",
				"org.kde.kwin.Scripting",
				"loadScript",
				GLib.Variant("(ss)", (str(path), name)),
			)[0]
			if scriptId < 0 or cancelled() or sessionLock.isLocked():
				return None

			call(
				owner,
				f"/Scripting/Script{scriptId}",
				"org.kde.kwin.Script",
				"run",
			)

			deadline = time.monotonic() + 1
			while not results and time.monotonic() < deadline:
				if cancelled() or sessionLock.isLocked():
					return None
				for _ in range(32):
					if not context.pending():
						break
					context.iteration(False)
				time.sleep(0.01)

		if results and not cancelled() and not sessionLock.isLocked():
			return results[0]

	except (GLib.Error, OSError, ValueError):
		return None
	finally:
		if attempted:
			try:
				call(
					owner,
					"/Scripting",
					"org.kde.kwin.Scripting",
					"unloadScript",
					GLib.Variant("(s)", (name,)),
				)
			except GLib.Error:
				pass
		if registration is not None:
			bus.unregister_object(registration)
		context.pop_thread_default()

	return None
