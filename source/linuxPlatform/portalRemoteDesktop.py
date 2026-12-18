"""User-authorized Wayland pointer control through the desktop portal."""

import math
import uuid

from gi.repository import GLib

from linuxPlatform.portalScreenCast import ScreenCastSession, _checkCancelled

_REMOTE = "org.freedesktop.portal.RemoteDesktop"
_POINTER = 2
_BTN_LEFT = 272


class RemoteDesktopSession(ScreenCastSession):
	"""Combined screen capture and explicitly authorized pointer control."""

	def __init__(self, cancelled=None):
		super().__init__(cancelled)
		self.devices = 0

	def start(self, restoreToken=None, *, multiple=False):
		"""Request screen capture and pointer access, without keyboard access."""
		if self.session is not None:
			raise RuntimeError("Remote desktop session already started")

		result = self._request(
			"CreateSession",
			"(a{sv})",
			(),
			{"session_handle_token": GLib.Variant("s", "linda_" + uuid.uuid4().hex)},
			interface=_REMOTE,
		)
		self.session = result["session_handle"]

		options = {
			"types": GLib.Variant("u", _POINTER),
			"persist_mode": GLib.Variant("u", 2),
		}

		if restoreToken:
			options["restore_token"] = GLib.Variant("s", restoreToken)

		self._request(
			"SelectDevices",
			"(oa{sv})",
			(self.session,),
			options,
			interface=_REMOTE,
		)

		self._request(
			"SelectSources",
			"(oa{sv})",
			(self.session,),
			{
				"types": GLib.Variant("u", 1),
				"multiple": GLib.Variant("b", multiple),
				"cursor_mode": GLib.Variant("u", 1),
			},
		)

		result = self._request(
			"Start",
			"(osa{sv})",
			(self.session, ""),
			{},
			interface=_REMOTE,
		)

		self.devices = result.get("devices", 0)
		self.streams = result.get("streams", ())
		self.restoreToken = result.get("restore_token")

		_checkCancelled(self.cancelled)

		if not self.devices & _POINTER:
			raise RuntimeError("Pointer permission not granted")

		if not self.streams or (not multiple and len(self.streams) != 1):
			raise RuntimeError("Unexpected number of remote desktop streams")

	def _validatePointer(self):
		_checkCancelled(self.cancelled)

		if self.session is None or not self.devices & _POINTER:
			raise RuntimeError("No authorized pointer session")

	def movePointer(self, streamIndex, x, y):
		"""Move within an authorized stream's logical coordinate space."""
		self._validatePointer()

		if not 0 <= streamIndex < len(self.streams):
			raise ValueError("Invalid pointer stream")

		nodeID, properties = self.streams[streamIndex]
		size = properties.get("size")

		if size is None or min(size) <= 0:
			raise RuntimeError("Missing logical stream dimensions")

		if not (math.isfinite(x) and math.isfinite(y) and 0 <= x < size[0] and 0 <= y < size[1]):
			raise ValueError("Pointer target outside authorized stream")

		self._call(
			_REMOTE,
			"NotifyPointerMotionAbsolute",
			GLib.Variant(
				"(oa{sv}udd)",
				(self.session, {}, nodeID, float(x), float(y)),
			),
			None,
		)

	def clickPrimary(self):
		"""Send a left-button press followed by a guaranteed release attempt."""
		self._validatePointer()

		session = self.session

		try:
			self._call(
				_REMOTE,
				"NotifyPointerButton",
				GLib.Variant("(oa{sv}iu)", (session, {}, _BTN_LEFT, 1)),
				None,
			)
		finally:
			self._call(
				_REMOTE,
				"NotifyPointerButton",
				GLib.Variant("(oa{sv}iu)", (session, {}, _BTN_LEFT, 0)),
				None,
			)

	def close(self):
		self.devices = 0
		super().close()
