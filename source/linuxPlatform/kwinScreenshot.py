"""Capture individual KDE Wayland windows through KWin."""

import os
import select
from threading import Event, Thread

from gi.repository import Gio, GLib
from PIL import Image

from linuxPlatform import sessionLock

_SERVICE = "org.kde.KWin.ScreenShot2"
_PATH = "/org/kde/KWin/ScreenShot2"
_MAX_PIXELS = 16_000_000
_MAX_BYTES = _MAX_PIXELS * 4


def _checkCancelled(cancelled):
	if sessionLock.isLocked():
		raise RuntimeError("Screen capture unavailable while locked")
	if cancelled is not None and cancelled.is_set():
		raise RuntimeError("Screen capture cancelled")


def captureActiveWindow(
	cancelled: Event | None = None,
	*,
	includeDecoration=True,
	withMetadata=False,
):
	"""Capture the active window on a background thread."""
	_checkCancelled(cancelled)
	bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
	pixels = bytearray()
	errors = []
	stop = Event()
	readFd, writeFd = os.pipe()

	def drain():
		try:
			while not stop.is_set():
				_checkCancelled(cancelled)
				if not select.select([readFd], [], [], 0.1)[0]:
					continue
				chunk = os.read(readFd, 65536)
				if not chunk:
					return
				if len(pixels) + len(chunk) > _MAX_BYTES:
					raise RuntimeError("Screenshot exceeds size limit")
				pixels.extend(chunk)
		except (RuntimeError, OSError) as error:
			errors.append(error)
		finally:
			os.close(readFd)

	fdList = Gio.UnixFDList.new()
	try:
		handle = fdList.append(writeFd)
	except GLib.Error:
		os.close(readFd)
		raise
	finally:
		os.close(writeFd)

	reader = Thread(target=drain, name="KWinScreenshotReader", daemon=True)
	reader.start()

	try:
		try:
			result, _ = bus.call_with_unix_fd_list_sync(
				_SERVICE,
				_PATH,
				_SERVICE,
				"CaptureActiveWindow",
				GLib.Variant(
					"(a{sv}h)",
					(
						{
							"include-decoration": GLib.Variant("b", includeDecoration),
							"include-cursor": GLib.Variant("b", False),
							"native-resolution": GLib.Variant("b", True),
						},
						handle,
					),
				),
				GLib.VariantType.new("(a{sv})"),
				Gio.DBusCallFlags.NONE,
				15000,
				fdList,
				None,
			)
		finally:
			for fd in fdList.steal_fds():
				os.close(fd)

		reader.join(timeout=5)
		if reader.is_alive():
			raise RuntimeError("Screenshot transfer timed out")
		if errors:
			raise errors[0]
		_checkCancelled(cancelled)
		metadata = result.unpack()[0]
		if withMetadata:
			windowInfo = _getWindowInfo(bus, metadata["windowId"])
			_checkCancelled(cancelled)
			return _decodeImage(metadata, pixels), metadata, windowInfo
		return _decodeImage(metadata, pixels)
	finally:
		stop.set()
		reader.join(timeout=1)


def _decodeImage(metadata, pixels) -> Image.Image:
	"""Validate and decode raw Qt screenshot data."""
	width = int(metadata["width"])
	height = int(metadata["height"])
	stride = int(metadata["stride"])
	imageFormat = int(metadata["format"])

	if metadata.get("type") != "raw":
		raise RuntimeError("Unexpected screenshot type")
	if width <= 0 or height <= 0 or width * height > _MAX_PIXELS:
		raise ValueError("Invalid screenshot dimensions")
	if stride < width * 4 or stride * height > _MAX_BYTES:
		raise ValueError("Invalid screenshot stride")
	if len(pixels) != stride * height:
		raise RuntimeError("Incomplete screenshot transfer")

	# Qt RGBX8888, RGBA8888 and RGBA8888_Premultiplied.
	if imageFormat == 16:
		mode, rawMode = "RGB", "RGBX"
	elif imageFormat == 17:
		mode, rawMode = "RGBA", "RGBA"
	elif imageFormat == 18:
		mode, rawMode = "RGBa", "RGBa"
	else:
		raise RuntimeError("Unsupported KWin screenshot format")

	with Image.frombytes(mode, (width, height), bytes(pixels), "raw", rawMode, stride, 1) as image:
		if mode == "RGBa":
			return image.convert("RGBA").convert("RGB")
		return image.convert("RGB")


def _getWindowInfo(bus, windowId):
	"""Obtain compositor information about the captured window."""
	result = bus.call_sync(
		"org.kde.KWin",
		"/KWin",
		"org.kde.KWin",
		"getWindowInfo",
		GLib.Variant("(s)", (windowId,)),
		GLib.VariantType.new("(a{sv})"),
		Gio.DBusCallFlags.NONE,
		5000,
		None,
	)
	return result.unpack()[0]


def cropObject(image, metadata, windowBounds, objectBounds):
	"""Map logical window coordinates to native screenshot pixels."""
	import math

	scale = float(metadata["scale"])
	if not math.isfinite(scale) or scale <= 0:
		raise ValueError("Invalid screenshot scale")

	wx, wy, ww, wh = windowBounds
	x, y, width, height = objectBounds

	if min(ww, wh, width, height) <= 0:
		raise ValueError("Invalid object dimensions")

	expected = (round(ww * scale), round(wh * scale))
	if any(abs(a - b) > 1 for a, b in zip(expected, image.size)):
		raise ValueError("Window geometry does not match screenshot")

	if not (wx <= x < x + width <= wx + ww and wy <= y < y + height <= wy + wh):
		raise ValueError("Object is outside its window")

	crop = (
		round((x - wx) * scale),
		round((y - wy) * scale),
		min(image.width, round((x - wx + width) * scale)),
		min(image.height, round((y - wy + height) * scale)),
	)

	if not (0 <= crop[0] < crop[2] <= image.width and 0 <= crop[1] < crop[3] <= image.height):
		raise ValueError("Invalid screenshot crop")

	return image.crop(crop)
