"""A stand-in for Xfce's settings service on the session bus, with the panel's settings alone.

It prints "ready" once it has the name. Each line of its standard input is a JSON object of the
settings to have from then on, by their full names, and it prints "ok" for each.
"""

import json
import sys

from gi.repository import Gio, GLib

BUS_NAME = "org.xfce.Xfconf"
PATH = "/org/xfce/Xfconf"
INTROSPECTION = f"""
<node>
	<interface name="{BUS_NAME}">
		<method name="GetAllProperties">
			<arg name="channel" type="s" direction="in"/>
			<arg name="property_base" type="s" direction="in"/>
			<arg name="properties" type="a{{sv}}" direction="out"/>
		</method>
	</interface>
</node>
"""

settings = {}


def onCall(_connection, _sender, _path, _interface, _method, parameters, invocation):
	channel, base = parameters.unpack()
	found = {}
	for name, value in settings.items():
		if channel == "xfce4-panel" and name.startswith(f"{base}/"):
			found[name] = GLib.Variant("s" if isinstance(value, str) else "u", value)
	invocation.return_value(GLib.Variant("(a{sv})", (found,)))


def main():
	connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
	interface = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION).lookup_interface(BUS_NAME)
	connection.register_object(PATH, interface, onCall, None, None)
	loop = GLib.MainLoop()

	def acquired(*_args):
		print("ready", flush=True)

	Gio.bus_own_name_on_connection(connection, BUS_NAME, Gio.BusNameOwnerFlags.NONE, acquired, None)

	def onLine(channel, _condition):
		line = channel.readline()
		if not line:
			loop.quit()
			return False
		settings.clear()
		settings.update(json.loads(line))
		print("ok", flush=True)
		return True

	channel = GLib.IOChannel.unix_new(sys.stdin.fileno())
	GLib.io_add_watch(channel, GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN | GLib.IOCondition.HUP, onLine)
	loop.run()


if __name__ == "__main__":
	sys.exit(main())
