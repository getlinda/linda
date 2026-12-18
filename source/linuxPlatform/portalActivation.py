"""Conservative validation of Wayland OCR activation targets."""

from PIL import ImageChops

from linuxPlatform.portalScreenCast import mapDesktopPoint


def monitorIdentity(properties):
	"""Return a stable monitor identity, excluding session-specific node IDs."""
	identifier = properties.get("mapping_id")
	position = properties.get("position")
	size = properties.get("size")

	if (
		not isinstance(identifier, str)
		or not identifier
		or position is None
		or size is None
		or len(position) != 2
		or len(size) != 2
		or min(size) <= 0
		or properties.get("source_type") != 1
	):
		raise LookupError("Monitor identity unavailable")

	return identifier, tuple(position), tuple(size)


def matchMonitor(originalProperties, currentStreams):
	"""Find the same monitor in a newly authorized portal session."""
	identity = monitorIdentity(originalProperties)

	matches = [
		index
		for index, (_, properties) in enumerate(currentStreams)
		if monitorIdentity(properties) == identity
	]

	if len(matches) != 1:
		raise LookupError("Original monitor changed or is ambiguous")

	return matches[0]


def validateTarget(original, current, bounds, mapping, *, margin=12):
	"""Reject changed or ambiguous recognition targets."""
	if original.size != current.size:
		raise LookupError("Recognition image dimensions changed")

	if original.mode != "RGB" or current.mode != "RGB":
		raise ValueError("Unexpected recognition image format")

	left, top, right, bottom = bounds

	if not (0 <= left < right <= original.width and 0 <= top < bottom <= original.height):
		raise LookupError("Invalid recognition target bounds")

	if not isinstance(margin, int) or margin < 0:
		raise ValueError("Invalid validation margin")

	x = (left + right) / 2
	y = (top + bottom) / 2

	index, logicalX, logicalY = mapDesktopPoint(mapping, x, y)

	for point in (
		(left, top),
		(right - 1, top),
		(left, bottom - 1),
		(right - 1, bottom - 1),
	):
		if mapDesktopPoint(mapping, *point)[0] != index:
			raise LookupError("Recognition target crosses monitor boundary")

	monitorBounds = next(rectangle for streamIndex, rectangle, _ in mapping if streamIndex == index)

	monitorLeft, monitorTop, monitorRight, monitorBottom = monitorBounds

	region = (
		max(monitorLeft, left - margin),
		max(monitorTop, top - margin),
		min(monitorRight, right + margin),
		min(monitorBottom, bottom + margin),
	)

	with (
		original.crop(region) as before,
		current.crop(region) as after,
		ImageChops.difference(before, after) as difference,
	):
		if difference.getbbox() is not None:
			raise LookupError("Recognition target appearance changed")

	return index, logicalX, logicalY


def activateDesktop(original, mapping, properties, bounds, cancelled, configDir, validateFocus):
	"""Activate a recognized desktop target after fresh validation."""
	from contextlib import ExitStack

	from linuxPlatform import portalAuthorization
	from linuxPlatform.portalRemoteDesktop import RemoteDesktopSession
	from linuxPlatform.portalScreenCast import _checkCancelled, composeDesktop

	token = None
	if configDir is not None:
		token = portalAuthorization.loadToken(configDir, "remoteDesktop")

	with RemoteDesktopSession(cancelled) as session:
		session.start(restoreToken=token, multiple=True)

		if configDir is not None:
			if session.restoreToken:
				portalAuthorization.saveToken(configDir, "remoteDesktop", session.restoreToken)
			else:
				portalAuthorization.clearToken(configDir, "remoteDesktop")

		_checkCancelled(cancelled)
		validateFocus()

		if len(properties) != len(session.streams):
			raise LookupError("Monitor selection changed")

		order = [matchMonitor(props, session.streams) for props in properties]

		if len(set(order)) != len(order):
			raise LookupError("Ambiguous monitor selection")

		def validateFrame():
			with ExitStack() as stack:
				captures = [
					(stack.enter_context(session.capture(index)), session.streams[index][1])
					for index in order
				]
				current, currentMapping = composeDesktop(captures, withMapping=True)
				stack.enter_context(current)

				if currentMapping != mapping:
					raise LookupError("Desktop geometry changed")

				return validateTarget(original, current, bounds, mapping)

		index, x, y = validateFrame()
		validateFocus()
		session.movePointer(order[index], x, y)

		if validateFrame() != (index, x, y):
			raise LookupError("Activation target changed")

		validateFocus()
		_checkCancelled(cancelled)
		session.clickPrimary()
