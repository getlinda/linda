"""Wayland pointer commands using verified geometry and authorized input."""

from gi.repository import GLib

from linuxPlatform import portalRemoteDesktop, sessionLock, waylandPointer

_controller = None


def _reportStatus(controller, status):
	import api
	import ui

	if _controller is not controller or sessionLock.isLocked():
		return

	messages = {
		# Translators: Pointer permission granted by the desktop portal.
		"authorized": _("Pointer access authorized. Repeat the mouse command."),
		# Translators: Pointer permission was denied.
		"denied": _("Pointer permission denied or cancelled."),
		# Translators: A requested pointer operation failed.
		"failed": _("Pointer operation failed or permission was revoked."),
		# Translators: The mouse was moved before a pending action could run.
		"stale": _("Mouse position changed. Repeat the command."),
		# Translators: A mouse click was successfully generated.
		"clicked": _("Mouse clicked"),
		# Translators: The pointer was successfully routed to the navigator.
		"moved": _("Mouse pointer moved to navigator object"),
		# Translators: The final location of the pointer could not be checked.
		"unverified": _("Unable to verify the new mouse position."),
		# Translators: The window geometry needed for routing could not be verified.
		"unavailable": _("Unable to route the mouse to this object."),
	}

	if status == "moved":
		result = waylandPointer.objectAtPointer()
		if result is not None:
			api.setMouseObject(result[0])

	message = messages.get(status)
	if message:
		ui.message(message)


def _readyController():
	global _controller
	import platformFeatures
	import queueHandler
	import ui

	if sessionLock.isLocked() or not waylandPointer.isAvailable():
		ui.message(platformFeatures.unavailableMessage(platformFeatures.Feature.POINTER))
		return None

	if _controller is None or _controller.state == "closed":

		def notify(status):
			queueHandler.queueFunction(
				queueHandler.eventQueue,
				_reportStatus,
				controller,
				status,
			)

		controller = portalRemoteDesktop.Controller(notify)
		_controller = controller
		# Translators: Instructions for granting mouse access on Wayland.
		ui.message(_("Authorize pointer access, then repeat the mouse command."))
		controller.start()
		return None

	if _controller.state != "ready":
		# Translators: The previous mouse operation has not finished.
		ui.message(_("A pointer operation is already pending."))
		return None

	return _controller


def click(button):
	import ui

	controller = _readyController()
	if controller is None:
		return

	sample = waylandPointer.currentSample()
	if sample is None:
		# Translators: Linda could not identify the pointer location.
		ui.message(_("Unable to determine the mouse position."))
		return

	if not controller.submit(portalRemoteDesktop.ClickRequest(sample, button)):
		# Translators: A mouse operation could not be queued.
		ui.message(_("Unable to perform the mouse operation."))


def routeToNavigator():
	import api
	import ui
	from utils.security import objectBelowLockScreenAndWindowsIsLocked

	from linuxPlatform.atspi import handler
	from linuxPlatform.atspi.client import NodeGone

	controller = _readyController()
	if controller is None:
		return

	obj = api.getNavigatorObject()
	sample = waylandPointer.currentSample()

	if obj is None or sample is None or sessionLock.isLocked():
		# Translators: A mouse routing target could not be established.
		ui.message(_("Unable to determine the mouse routing target."))
		return

	if objectBelowLockScreenAndWindowsIsLocked(obj):
		return

	node = getattr(obj, "node", None)
	if node is None:
		# Translators: The navigator object has no location.
		ui.message(_("Object has no location"))
		return

	point = None
	try:
		from NVDAObjects.AtSpi.textInfo import AtspiTextInfo

		review = api.getReviewPosition()
		if (
			isinstance(review, AtspiTextInfo)
			and getattr(review.obj, "node", None) == node
			and not objectBelowLockScreenAndWindowsIsLocked(review.obj)
		):
			position = review.pointAtStart
			if position is not None:
				point = (position.x, position.y)
	except (AttributeError, LookupError, NotImplementedError, RuntimeError):
		pass

	target = None
	try:
		client = handler.client()
		applications = list(handler.applications())
		result = waylandPointer.routePlan(sample, client, applications, node, point=point)
		if result is None:
			target = waylandPointer.crossWindowTarget(
				sample,
				client,
				applications,
				node,
				point=point,
			)
	except (GLib.Error, NodeGone):
		result = None
		target = None

	if result is not None:
		destination, dx, dy = result
		request = portalRemoteDesktop.MoveRequest(sample, destination, dx, dy)
	elif target is not None:

		def prepare(cancelled):
			return waylandPointer.prepareCrossWindowMove(sample, target, cancelled)

		request = portalRemoteDesktop.DeferredMoveRequest(sample, prepare)
	else:
		# Translators: The pointer cannot be routed to this object.
		ui.message(_("Unable to route the mouse to this object."))
		return

	if not controller.submit(request):
		# Translators: A mouse operation could not be queued.
		ui.message(_("Unable to perform the mouse operation."))


def terminate():
	global _controller
	controller, _controller = _controller, None
	if controller is not None:
		controller.stop()
