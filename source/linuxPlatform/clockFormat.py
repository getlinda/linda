"""Whether the desktop's own clock counts 12 or 24 hours.

Windows keeps the user's choice of clock in their regional settings, where GetTimeFormatEx finds it. On
Linux the locale only has a usual clock, and each desktop keeps the user's choice somewhere of its own.
"""

import configparser
import os
import re
import threading
from collections.abc import Callable

from logHandler import log

from linuxPlatform import posixLocale, xdg

#: What MATE's panel calls its clock.
_MATE_CLOCK = "ClockAppletFactory::ClockApplet"
#: Where Plasma keeps the desktop's and the panels' widgets, under the user's configuration directory.
_PLASMA_WIDGETS = "plasma-org.kde.plasma.desktop-appletsrc"
_PLASMA_CLOCK = "org.kde.plasma.digitalclock"
#: The digital clock among the kinds the clock on Xfce's panel can be, and the one it starts as.
_XFCE_DIGITAL = 2
#: How long Xfce's settings service has to answer.
_XFCONF_TIMEOUT_MS = 1000
#: strftime's directives for the hour, with the flags and the width glibc allows before the letter.
_HOUR_DIRECTIVE = re.compile(r"%[-_0^#]*[0-9]*[EO]?([HIRTklr])")


def _settings(schemaId: str, key: str, path: str | None):
	"""The GSettings that hold a key, or None when it cannot be read.

	:param path: Where the settings are kept, for a schema that does not say so itself.
	"""
	from gi.repository import Gio, GObject

	schemas = Gio.SettingsSchemaSource.get_default()
	schema = schemas.lookup(schemaId, True) if schemas is not None else None
	# GLib aborts the process on a schema or a key that is not installed.
	if schema is None or not schema.has_key(key):
		log.debug(f"Clock format: {schemaId} {key} is not installed")
		return None
	settings = Gio.Settings.new_full(schema, None, path)
	backend = GObject.type_name(settings.get_property("backend").__gtype__).lower()
	asked = os.environ.get("GSETTINGS_BACKEND", "").lower()
	# Without dconf's module GLib keeps settings of its own, which are not the desktop's.
	if "dconf" not in backend and not (asked and asked in backend):
		log.debug("Clock format: GSettings has no dconf module here")
		return None
	return settings


def _setting(schemaId: str, key: str, path: str | None = None) -> object:
	"""The value of a GSettings key, its default included, or None when it cannot be read."""
	settings = _settings(schemaId, key, path)
	return None if settings is None else settings.get_value(key).unpack()


def _gnome() -> bool | None:
	settings = _settings("org.gnome.desktop.interface", "clock-format", None)
	if settings is None:
		return None
	chosen = settings.get_user_value("clock-format")
	if chosen is None:
		# GNOME starts with the 24-hour clock, but for American English, whose translation of the default is
		# the 12-hour one. GLib would translate it for the process's locale, which NVDA sets to its interface
		# language, rather than for the user's.
		return posixLocale.timeLocale() != "en_US"
	return chosen.unpack() == "24h"


def _cinnamon() -> bool | None:
	return _setting("org.cinnamon.desktop.interface", "clock-use-24h")


def _mate() -> bool | None:
	for name in _setting("org.mate.panel", "object-id-list") or ():
		path = f"/org/mate/panel/objects/{name}/"
		if _setting("org.mate.panel.object", "applet-iid", path) == _MATE_CLOCK:
			chosen = _setting("org.mate.panel.applet.clock", "format", f"{path}prefs/")
			# The others are Internet time, Unix time and a format of the user's own.
			return {"12-hour": False, "24-hour": True}.get(chosen)
	return None


def _plasma() -> bool | None:
	widgets = configparser.RawConfigParser(strict=False, delimiters=("=",), allow_no_value=True)
	widgets.optionxform = str
	try:
		with open(os.path.join(xdg.configHome(), _PLASMA_WIDGETS), encoding="utf-8") as f:
			widgets.read_file(f)
	except (OSError, UnicodeDecodeError, configparser.Error) as e:
		log.debug(f"Clock format: Plasma's widgets cannot be read: {e}")
		return None
	for name, widget in widgets.items():
		if widget.get("plugin") == _PLASMA_CLOCK:
			chosen = widgets.get(f"{name}][Configuration][Appearance", "use24hFormat", fallback=None)
			# Qt's check states. The one between them, 1, is the default, and follows the locale.
			return {"0": False, "2": True}.get(chosen)
	return None


def _readXfce() -> bool | None:
	from gi.repository import Gio, GLib

	try:
		(plugins,) = (
			Gio.bus_get_sync(Gio.BusType.SESSION, None)
			.call_sync(
				"org.xfce.Xfconf",
				"/org/xfce/Xfconf",
				"org.xfce.Xfconf",
				"GetAllProperties",
				GLib.Variant("(ss)", ("xfce4-panel", "/plugins")),
				GLib.VariantType.new("(a{sv})"),
				Gio.DBusCallFlags.NO_AUTO_START,
				_XFCONF_TIMEOUT_MS,
				None,
			)
			.unpack()
		)
	except GLib.Error as e:
		log.debug(f"Clock format: Xfce's panel settings cannot be read: {e}")
		return None
	for name, plugin in sorted(plugins.items()):
		if plugin == "clock":
			if plugins.get(f"{name}/mode", _XFCE_DIGITAL) != _XFCE_DIGITAL:
				return None
			# Xfce keeps no format until the user chooses one, and shows this one meanwhile, in any language.
			pattern = plugins.get(f"{name}/digital-time-format", "%R")
			if not isinstance(pattern, str):
				return None
			# A doubled percent introduces a literal, including in "%%H".
			hour = _HOUR_DIRECTIVE.search(pattern.replace("%%", " "))
			return hour.group(1) in "HRTk" if hour else None
	return None


_xfceLock = threading.Lock()
_xfceChoice: bool | None = None
_xfceWorker: threading.Thread | None = None


def _refreshXfce() -> None:
	global _xfceChoice
	choice = _readXfce()
	with _xfceLock:
		_xfceChoice = choice


def _xfce() -> bool | None:
	"""Use the last reply or the locale while a single worker refreshes the preference."""
	global _xfceWorker
	with _xfceLock:
		if _xfceWorker is None or not _xfceWorker.is_alive():
			_xfceWorker = threading.Thread(target=_refreshXfce, name="lindaXfceClock", daemon=True)
			_xfceWorker.start()
		return _xfceChoice


#: How to read each desktop's choice, by the desktop's name in XDG_CURRENT_DESKTOP.
_DESKTOPS: dict[str, Callable[[], bool | None]] = {
	"Budgie": _gnome,
	"GNOME": _gnome,
	"KDE": _plasma,
	"MATE": _mate,
	"X-Cinnamon": _cinnamon,
	"XFCE": _xfce,
}


def is24Hour() -> bool | None:
	"""Whether the running desktop's clock counts 24 hours, or None to go by the user's locale. Xfce's
	preference is refreshed in the background."""
	for desktop in xdg.currentDesktops():
		if read := _DESKTOPS.get(desktop):
			return read()
	return None
