"""Wayland screen capture through the XDG ScreenCast portal and PipeWire."""

import os
import time
import uuid
from threading import Event

from gi.repository import Gio, GLib
from PIL import Image

from linuxPlatform import sessionLock

_SERVICE = "org.freedesktop.portal.Desktop"
_DESKTOP = "/org/freedesktop/portal/desktop"
_SCREENCAST = "org.freedesktop.portal.ScreenCast"
_REQUEST = "org.freedesktop.portal.Request"
_SESSION = "org.freedesktop.portal.Session"
_MAX_PIXELS = 16_000_000


def _checkCancelled(cancelled):
	if sessionLock.isLocked():
		raise RuntimeError("Screen capture unavailable while locked")
	if cancelled is not None and cancelled.is_set():
		raise RuntimeError("Screen capture cancelled")


class ScreenCastSession:
	"""A short-lived, user-authorized screen capture session."""

	def __init__(self, cancelled: Event | None = None):
		self.cancelled = cancelled
		self.context = GLib.MainContext.new()
		self.bus = None
		self.session = None
		self.streams = ()
		self.restoreToken = None

	def __enter__(self):
		_checkCancelled(self.cancelled)
		self.context.push_thread_default()
		try:
			self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
		except BaseException:
			self.context.pop_thread_default()
			raise
		return self

	def __exit__(self, *args):
		try:
			self.close()
		finally:
			self.context.pop_thread_default()

	def _call(self, interface, method, parameters, replyType, path=_DESKTOP):
		return self.bus.call_sync(
			_SERVICE,
			path,
			interface,
			method,
			parameters,
			GLib.VariantType.new(replyType) if replyType else None,
			Gio.DBusCallFlags.NONE,
			5000,
			None,
		)

	def _request(self, method, signature, args, options, *, interface=_SCREENCAST):
		_checkCancelled(self.cancelled)
		token = "linda_" + uuid.uuid4().hex
		sender = self.bus.get_unique_name()[1:].replace(".", "_")
		handle = f"{_DESKTOP}/request/{sender}/{token}"
		options = dict(options)
		options["handle_token"] = GLib.Variant("s", token)

		responses = []
		loop = GLib.MainLoop.new(self.context, False)
		deadline = time.monotonic() + 120

		def response(connection, sender, path, interface, signal, parameters):
			responses.append(parameters.unpack())
			loop.quit()

		def poll(*args):
			if (
				sessionLock.isLocked()
				or (self.cancelled is not None and self.cancelled.is_set())
				or time.monotonic() >= deadline
			):
				loop.quit()
				return False
			return True

		subscription = self.bus.signal_subscribe(
			_SERVICE,
			_REQUEST,
			"Response",
			handle,
			None,
			Gio.DBusSignalFlags.NONE,
			response,
		)
		timer = GLib.timeout_source_new(100)
		timer.set_callback(poll)
		timer.attach(self.context)

		try:
			reply = self._call(
				interface,
				method,
				GLib.Variant(signature, (*args, options)),
				"(o)",
			)
			if reply.unpack()[0] != handle:
				raise RuntimeError("Unexpected portal request handle")

			if not responses:
				loop.run()

			if not responses:
				_checkCancelled(self.cancelled)
				raise RuntimeError("Screen capture authorization timed out")

			code, result = responses[0]
			if code != 0:
				raise RuntimeError("Screen capture authorization denied or cancelled")

			return result
		finally:
			timer.destroy()
			self.bus.signal_unsubscribe(subscription)
			if not responses:
				try:
					self._call(_REQUEST, "Close", None, None, handle)
				except GLib.Error:
					pass

	def start(self, restoreToken=None, *, multiple=False):
		"""Request permission to capture one or more monitors."""
		if self.session is not None:
			raise RuntimeError("Screen capture session already started")

		result = self._request(
			"CreateSession",
			"(a{sv})",
			(),
			{"session_handle_token": GLib.Variant("s", "linda_" + uuid.uuid4().hex)},
		)
		self.session = result["session_handle"]

		options = {
			"types": GLib.Variant("u", 1),
			"multiple": GLib.Variant("b", multiple),
			"cursor_mode": GLib.Variant("u", 1),
			"persist_mode": GLib.Variant("u", 2),
		}
		if restoreToken:
			options["restore_token"] = GLib.Variant("s", restoreToken)

		self._request(
			"SelectSources",
			"(oa{sv})",
			(self.session,),
			options,
		)
		result = self._request(
			"Start",
			"(osa{sv})",
			(self.session, ""),
			{},
		)
		self.streams = result.get("streams", ())
		self.restoreToken = result.get("restore_token")
		_checkCancelled(self.cancelled)

		if not self.streams or (not multiple and len(self.streams) != 1):
			raise RuntimeError("Unexpected number of monitor streams")

	def capture(self, streamIndex=0):
		"""Return one RGB image from the authorized PipeWire stream."""
		_checkCancelled(self.cancelled)

		import gi

		gi.require_version("Gst", "1.0")
		gi.require_version("GstVideo", "1.0")
		from gi.repository import Gst, GstVideo

		Gst.init(None)

		if not 0 <= streamIndex < len(self.streams):
			raise RuntimeError("No authorized monitor stream")

		nodeID, _properties = self.streams[streamIndex]
		reply, fdList = self.bus.call_with_unix_fd_list_sync(
			_SERVICE,
			_DESKTOP,
			_SCREENCAST,
			"OpenPipeWireRemote",
			GLib.Variant("(oa{sv})", (self.session, {})),
			GLib.VariantType.new("(h)"),
			Gio.DBusCallFlags.NONE,
			5000,
			None,
			None,
		)
		fd = fdList.get(reply.unpack()[0])
		pipeline = None

		try:
			pipeline = Gst.parse_launch(
				f"pipewiresrc fd={fd} path={int(nodeID)} "
				"! videoconvert ! video/x-raw,format=RGB "
				"! appsink name=sink max-buffers=1 drop=true sync=false"
			)
			sink = pipeline.get_by_name("sink")
			if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
				raise RuntimeError("Unable to start PipeWire capture")

			deadline = time.monotonic() + 10
			sample = None
			while sample is None and time.monotonic() < deadline:
				_checkCancelled(self.cancelled)
				sample = sink.emit("try-pull-sample", 100 * Gst.MSECOND)

			if sample is None:
				raise RuntimeError("No PipeWire video frame received")

			info = GstVideo.VideoInfo.new_from_caps(sample.get_caps())
			width, height = info.width, info.height
			if min(width, height) <= 0 or width * height > _MAX_PIXELS:
				raise RuntimeError("Invalid screen capture dimensions")

			buffer = sample.get_buffer()
			meta = GstVideo.buffer_get_video_meta(buffer)
			stride = meta.stride[0] if meta else info.stride[0]
			offset = meta.offset[0] if meta else info.offset[0]

			ok, mapped = buffer.map(Gst.MapFlags.READ)
			if not ok:
				raise RuntimeError("Unable to map PipeWire video frame")

			try:
				if stride < width * 3 or offset < 0 or offset + stride * height > len(mapped.data):
					raise RuntimeError("Invalid PipeWire video buffer")

				_checkCancelled(self.cancelled)
				return Image.frombytes(
					"RGB",
					(width, height),
					bytes(mapped.data[offset : offset + stride * height]),
					"raw",
					"RGB",
					stride,
					1,
				)
			finally:
				buffer.unmap(mapped)
		finally:
			if pipeline is not None:
				pipeline.set_state(Gst.State.NULL)
			try:
				os.close(fd)
			except OSError:
				pass

	def close(self):
		"""Release screen capture permission for this session."""
		if self.session is None:
			return

		session = self.session
		self.session = None
		self.streams = ()

		try:
			self._call(_SESSION, "Close", None, None, session)
		except GLib.Error:
			pass


def composeDesktop(captures, *, withMapping=False):
	"""Compose monitor images using their logical desktop geometry."""
	import math

	if not captures:
		raise RuntimeError("No monitor images available")

	monitors = []
	scale = 1.0

	for image, properties in captures:
		position = properties.get("position")
		size = properties.get("size")

		if len(captures) == 1:
			position = position or (0, 0)
			size = size or image.size

		if position is None or size is None:
			raise RuntimeError("Missing monitor geometry")

		x, y = position
		width, height = size

		if min(width, height) <= 0:
			raise RuntimeError("Invalid monitor geometry")

		scale = max(
			scale,
			image.width / width,
			image.height / height,
		)
		monitors.append((image, x, y, width, height))

	left = min(x for _, x, _, _, _ in monitors)
	top = min(y for _, _, y, _, _ in monitors)
	right = max(x + width for _, x, _, width, _ in monitors)
	bottom = max(y + height for _, _, y, _, height in monitors)

	width = right - left
	height = bottom - top

	scale = min(scale, math.sqrt(_MAX_PIXELS / (width * height)))

	canvasSize = (
		max(1, int(width * scale)),
		max(1, int(height * scale)),
	)

	if canvasSize[0] * canvasSize[1] > _MAX_PIXELS:
		raise RuntimeError("Desktop image exceeds size limit")

	canvas = Image.new("RGB", canvasSize)
	mapping = []

	try:
		for index, (image, x, y, width, height) in enumerate(monitors):
			x1 = int((x - left) * scale)
			y1 = int((y - top) * scale)
			x2 = int((x + width - left) * scale)
			y2 = int((y + height - top) * scale)
			targetSize = (x2 - x1, y2 - y1)
			mapping.append((index, (x1, y1, x2, y2), (width, height)))

			if min(targetSize) <= 0:
				raise RuntimeError("Invalid composed monitor dimensions")

			if image.size == targetSize:
				canvas.paste(image, (x1, y1))
			else:
				with image.resize(
					targetSize,
					Image.Resampling.LANCZOS,
				) as resized:
					canvas.paste(resized, (x1, y1))

		return (canvas, tuple(mapping)) if withMapping else canvas
	except BaseException:
		canvas.close()
		raise


def captureDesktop(cancelled=None, configDir=None, *, withMapping=False):
	"""Capture all monitors authorized by the user."""
	from linuxPlatform import portalAuthorization

	captures = []
	token = None

	if configDir is not None:
		try:
			token = portalAuthorization.loadToken(configDir, "screenCast")
		except (OSError, RuntimeError, ValueError):
			pass

	try:
		with ScreenCastSession(cancelled) as session:
			session.start(restoreToken=token, multiple=True)

			if configDir is not None:
				try:
					if session.restoreToken:
						portalAuthorization.saveToken(
							configDir,
							"screenCast",
							session.restoreToken,
						)
					else:
						portalAuthorization.clearToken(configDir, "screenCast")
				except (OSError, RuntimeError, ValueError):
					pass

			for index, (_, properties) in enumerate(session.streams):
				_checkCancelled(cancelled)
				captures.append((session.capture(index), properties))

			_checkCancelled(cancelled)
			if withMapping:
				image, mapping = composeDesktop(captures, withMapping=True)
				return image, mapping, tuple(dict(props) for _, props in captures)
			return composeDesktop(captures)
	finally:
		for image, _ in captures:
			image.close()


def mapDesktopPoint(mapping, x, y):
	"""Convert a composed image point to stream-relative logical coordinates."""
	import math

	if not math.isfinite(x) or not math.isfinite(y):
		raise ValueError("Invalid desktop point")

	matches = []

	for index, (left, top, right, bottom), (width, height) in mapping:
		if left <= x < right and top <= y < bottom:
			if min(width, height, right - left, bottom - top) <= 0:
				raise ValueError("Invalid monitor mapping")

			logicalX = (x - left) * width / (right - left)
			logicalY = (y - top) * height / (bottom - top)

			matches.append((index, logicalX, logicalY))

	if len(matches) != 1:
		raise LookupError("Desktop point has no unambiguous monitor")

	return matches[0]
