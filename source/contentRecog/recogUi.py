# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2017-2025 NV Access Limited, James Teh, Leonard de Ruijter, Cyrille Bougot, Cary-rowen, hwf1324
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""User interface for content recognition.
This module provides functionality to capture an image from the screen
for the current navigator object, pass it to a content recognizer for recognition
and present the result to the user so they can read it with cursor keys, etc.
NVDA scripts or GUI call the L{recognizeNavigatorObject} function with the recognizer they wish to use.
"""

from typing import TYPE_CHECKING

import api
import browseMode
import controlTypes
import core
import cursorManager
import eventHandler
import exceptions
import NVDAObjects
import queueHandler
import textInfos
import ui
from linuxPlatform import displayServer, pointer, screenBitmap, x11Windows
from logHandler import log
from NVDAObjects.behaviors import LiveText
from scriptHandler import script
from speech import sayAll

from . import ContentRecognizer, RecogImageInfo, RecognitionResult, onRecognizeResultCallbackT
from .tesseractOcr import NoTextRecognized

if TYPE_CHECKING:
	import inputCore


def _shouldBlockScreenCurtainEnable(focusObj: NVDAObjects.NVDAObject) -> bool:
	"""Return whether enabling Screen Curtain should be blocked for an active recognition result."""
	# Capture reads the screen as X has it even with the gamma curtain on.
	return False


def _captureImage(imageInfo: RecogImageInfo):
	image = screenBitmap.capturePillowImage(
		imageInfo.screenLeft,
		imageInfo.screenTop,
		imageInfo.screenWidth,
		imageInfo.screenHeight,
	)
	size = (imageInfo.recogWidth, imageInfo.recogHeight)
	if image.size != size:
		from PIL import Image

		image = image.resize(size, Image.Resampling.LANCZOS)
	return image


class RecogResultNVDAObject(cursorManager.CursorManager, NVDAObjects.NVDAObject):
	"""Fake NVDAObject used to present a recognition result in a cursor manager.
	This allows the user to read the result with cursor keys, etc.
	Pressing enter will activate (e.g. click) the text at the cursor.
	Pressing escape dismisses the recognition result.
	"""

	keepsGesturesFromApplication = True
	role = controlTypes.Role.DOCUMENT
	# Translators: The title of the document used to present the result of content recognition.
	name = _("Result")
	treeInterceptor = None

	def __init__(self, result=None, obj=None):
		self.parent = parent = api.getFocusObject()
		self._originalForeground = api.getForegroundObject()
		self._sourceObject = obj if obj is not None else parent
		self._sourceLocation = self._sourceObject.location
		self._isWayland = displayServer.saysWayland()
		self._originalWindow = None if self._isWayland else x11Windows.activeWindow()
		self._originalWindowLocation = (
			x11Windows.location(self._originalWindow) if self._originalWindow else None
		)
		self.processID = parent.processID
		self._shouldSayAllOnFirstFocus = False
		self.result = result
		if result:
			self._selection = self.makeTextInfo(textInfos.POSITION_FIRST)
		super().__init__()

	def makeTextInfo(self, position):
		# Maintain our own fake selection/caret.
		if position == textInfos.POSITION_SELECTION:
			ti = self._selection.copy()
		elif position == textInfos.POSITION_CARET:
			ti = self._selection.copy()
			ti.collapse()
		else:
			ti = self.result.makeTextInfo(self, position)
		return ti

	def setFocus(self):
		ti = self.parent.treeInterceptor
		if isinstance(ti, browseMode.BrowseModeDocumentTreeInterceptor):
			# Normally, when entering browse mode from a descendant (e.g. dialog),
			# we want the cursor to move to the focus (#3145).
			# However, we don't want this for recognition results, as these aren't focusable.
			ti._enteringFromOutside = True
		# This might get called from a background thread and all NVDA events must run in the main thread.
		eventHandler.queueEvent("gainFocus", self)

	def _get_hasFocus(self) -> bool:
		return self is api.getFocusObject()

	def _get_isInForeground(self) -> bool:
		return (
			self.hasFocus
			and self._originalForeground is not None
			and api.getForegroundObject() == self._originalForeground
			and self.parent.isInForeground
		)

	def _validateActivationPoint(self, x, y):
		if not self.isInForeground:
			raise LookupError("Recognition result is no longer foreground")

		if (
			not self._originalWindow
			or self._originalWindowLocation is None
			or x11Windows.activeWindow() != self._originalWindow
			or x11Windows.location(self._originalWindow) != self._originalWindowLocation
		):
			raise LookupError("Original window changed")

		if (
			self._sourceLocation is None
			or self._sourceObject.location != self._sourceLocation
			or not self._sourceObject.isInForeground
			or self._sourceObject.processID != self.parent.processID
		):
			raise LookupError("Recognition source changed")

		left, top, width, height = self._sourceLocation
		if not (left <= x < left + width and top <= y < top + height):
			raise LookupError("Activation outside recognition source")

		if pointer.windowAt(x, y) != self._originalWindow:
			raise LookupError("Activation target is obscured")

	def script_activatePosition(self, gesture):
		if self._isWayland:
			# Translators: Reported when activating recognized text on Wayland.
			ui.message(_("Activating recognized text is not yet supported on Wayland"))
			return
		try:
			import mouseHandler

			selection = self._selection
			offset = selection._startOffset
			if offset >= selection._getStoryLength():
				raise LookupError("No word at cursor")

			rect = selection._getBoundingRectFromOffset(offset)
			if rect.width <= 0 or rect.height <= 0:
				raise LookupError("Invalid word bounds")

			x = rect.left + rect.width // 2
			y = rect.top + rect.height // 2

			self._validateActivationPoint(x, y)

			oldX, oldY = pointer.position()
			try:
				pointer.moveTo(x, y)
				self._validateActivationPoint(x, y)
				if pointer.position() != (x, y):
					raise LookupError("Pointer position changed")
				mouseHandler.doPrimaryClick()
			finally:
				pointer.moveTo(oldX, oldY)
		except Exception:  # noqa: BLE001
			log.debugWarning("Recognition result activation unavailable", exc_info=True)
			# Translators: Reported when recognized content cannot be activated.
			ui.message(_("Unable to activate recognized text"))

	# Translators: Describes a command.
	script_activatePosition.__doc__ = _("Activates the text at the cursor if possible")

	def script_exit(self, gesture):
		eventHandler.executeEvent("gainFocus", self.parent)

	# Translators: Describes a command.
	script_exit.__doc__ = _("Dismiss the recognition result")

	# The find commands are tricky to support because they pop up dialogs.
	# This moves the focus, so we lose our fake focus.
	# See https://github.com/nvaccess/nvda/pull/7361#issuecomment-314698991
	def script_find(self, gesture):
		# Translators: Reported when a user tries to use a find command when it isn't supported.
		ui.message(_("Not supported in this document"))

	def script_findNext(self, gesture):
		# Translators: Reported when a user tries to use a find command when it isn't supported.
		ui.message(_("Not supported in this document"))

	def script_findPrevious(self, gesture):
		# Translators: Reported when a user tries to use a find command when it isn't supported.
		ui.message(_("Not supported in this document"))

	__gestures = {  # noqa: RUF012
		"kb:enter": "activatePosition",
		"kb:space": "activatePosition",
		"kb:escape": "exit",
	}


class RefreshableRecogResultNVDAObject(RecogResultNVDAObject, LiveText):
	"""NVDA Object that itself is responsible for fetching the recognizition result.
	It is also able to refresh the result at intervals or on demand when the recognizer supports it.
	"""

	def __init__(
		self,
		recognizer: ContentRecognizer,
		imageInfo: RecogImageInfo,
		obj: NVDAObjects.NVDAObject | None = None,
	):
		self.recognizer = recognizer
		self.imageInfo = imageInfo
		self._recognitionGeneration = 0
		super().__init__(result=None, obj=obj)
		LiveText.initOverlayClass(self)

	def _recognize(self, onResult: onRecognizeResultCallbackT):
		if self.result and not self.hasFocus:
			# We've already recognized once, so we did have focus, but we don't any
			# more. This means the user dismissed the recognition result, so we
			# shouldn't recognize again.
			return
		self._recognitionGeneration += 1
		generation = self._recognitionGeneration

		def deliverResult(result):
			if generation == self._recognitionGeneration:
				onResult(result)

		def queueResult(result):
			queueHandler.queueFunction(queueHandler.eventQueue, deliverResult, result)

		imgInfo = self.imageInfo
		try:
			if self.result and (
				not self.isInForeground
				or not self._originalWindow
				or self._originalWindowLocation is None
				or x11Windows.activeWindow() != self._originalWindow
				or x11Windows.location(self._originalWindow) != self._originalWindowLocation
				or self._sourceObject.location != self._sourceLocation
				or not self._sourceObject.isInForeground
			):
				raise RuntimeError("Recognition source changed; start a new recognition")
			pixels = _captureImage(imgInfo)
		except (RuntimeError, ValueError, OSError, exceptions.CallCancelled) as e:
			onResult(e)
			return
		self.recognizer.recognize(pixels, self.imageInfo, queueResult)

	def _onFirstResult(self, result: RecognitionResult | Exception):
		global _activeRecog
		if _activeRecog is not self:
			return
		_activeRecog = None
		if api.getFocusObject() is not self.parent:
			return
		if isinstance(result, NoTextRecognized):
			ui.message(_("No text recognized"))
			return
		# This might get called from a background thread, so any UI calls must be queued to the main thread.
		if isinstance(result, Exception):
			log.error(f"Recognition failed: {result}")
			queueHandler.queueFunction(
				queueHandler.eventQueue,
				ui.message,
				# Translators: Reported when recognition (e.g. OCR) fails.
				_("Recognition failed"),
			)
			return
		self.result = result
		self._selection = self.makeTextInfo(textInfos.POSITION_FIRST)
		# This method queues an event to the main thread.
		self.setFocus()
		if self.recognizer.autoSayAllOnResult:
			self._shouldSayAllOnFirstFocus = True
		if self.recognizer.allowAutoRefresh:
			self._scheduleRecognize()

	def _scheduleRecognize(self):
		core.callLater(self.recognizer.autoRefreshInterval, self._recognize, self._onResult)

	@script(
		# Translators: Describes a command.
		description=_("Refresh the recognition result"),
		gesture="kb:NVDA+f5",
	)
	def script_refreshBuffer(self, gesture: "inputCore.InputGesture") -> None:
		if self._isWayland:
			# Translators: Reported when refreshing recognized text on Wayland.
			ui.message(_("Recognition refresh is not yet supported on Wayland"))
			return
		if self.recognizer.allowAutoRefresh:
			# Translators: Reported when a manual update of a content recognition result (e.g. OCR result) is
			# requested, but the content is already updated automatically.
			ui.message(_("The result of content recognition is already automatically updated"))
			return
		# Translators: Reported when a manual recognition refresh begins.
		ui.message(_("Refreshing recognition"))
		core.callLater(0, self._recognize, self._onResult)

	def _onResult(self, result: RecognitionResult | Exception):
		if not self.hasFocus:
			# The user has dismissed the recognition result.
			return
		if isinstance(result, NoTextRecognized):
			ui.message(_("No text recognized"))
			if self.recognizer.allowAutoRefresh:
				self._scheduleRecognize()
			return
		if isinstance(result, Exception):
			log.error(f"Refresh recognition failed: {result}")
			queueHandler.queueFunction(
				queueHandler.eventQueue,
				ui.message,
				# Translators: Reported when recognition (e.g. OCR) fails during automatic refresh.
				_("Refresh of recognition result failed"),
			)
			self.stopMonitoring()
			return
		self.result = result
		# The current selection refers to the old result. We need to refresh that,
		# but try to keep the same cursor position.
		self.selection = self.makeTextInfo(self._selection.bookmark)
		# Tell LiveText that our text has changed.
		self.event_textChange()
		if not self.recognizer.allowAutoRefresh:
			# Translators: Reported when a manual recognition refresh succeeds.
			ui.message(_("Recognition refreshed"))
		if self.recognizer.allowAutoRefresh:
			self._scheduleRecognize()

	def event_gainFocus(self):
		super().event_gainFocus()
		if self._shouldSayAllOnFirstFocus:
			self._shouldSayAllOnFirstFocus = False
			sayAll.SayAllHandler.readText(sayAll.CURSOR.CARET)
		if self.recognizer.allowAutoRefresh:
			# Make LiveText watch for and report new text.
			self.startMonitoring()

	def event_loseFocus(self):
		self._recognitionGeneration += 1
		self.recognizer.cancel()
		# note: If monitoring has not been started, this will have no effect.
		self.stopMonitoring()
		super().event_loseFocus()

	def start(self):
		self._recognize(self._onFirstResult)


#: Keeps track of the recognition in progress, if any.
_activeRecog = None
# Register the fake NVDA object class.
api.fakeNVDAObjectClasses.add(RecogResultNVDAObject)


def _recognizeObject(recognizer: ContentRecognizer, nav):
	"""User interface function to recognize content in the navigator object.
	This should be called from a script or in response to a GUI action.
	@param recognizer: The content recognizer to use.
	"""
	global _activeRecog
	if isinstance(api.getFocusObject(), RecogResultNVDAObject):
		# Translators: Reported when content recognition (e.g. OCR) is attempted,
		# but the user is already reading a content recognition result.
		ui.message(_("Already in a content recognition result"))
		return
	if not recognizer.validateObject(nav):
		return
	# Translators: Reported when content recognition (e.g. OCR) is attempted,
	# but the content is not visible.
	notVisibleMsg = _("Content is not visible")
	try:
		left, top, width, height = nav.location
	except TypeError:
		log.debugWarning("Object returned location %r" % nav.location)  # noqa: UP031
		ui.message(notVisibleMsg)
		return
	if not recognizer.validateCaptureBounds(nav.location):
		return
	try:
		imgInfo = RecogImageInfo.createFromRecognizer(left, top, width, height, recognizer)
	except ValueError:
		ui.message(notVisibleMsg)
		return
	if _activeRecog:
		_activeRecog.recognizer.cancel()
	# Translators: Reporting when content recognition (e.g. OCR) begins.
	ui.message(_("Recognizing"))
	_activeRecog = RefreshableRecogResultNVDAObject(recognizer=recognizer, imageInfo=imgInfo, obj=nav)
	_activeRecog.start()


def recognizeNavigatorObject(recognizer: ContentRecognizer):
	"""Recognize the current navigator object."""
	_recognizeObject(recognizer, api.getNavigatorObject())


def recognizeForegroundWindow(recognizer: ContentRecognizer):
	"""Recognize the current foreground window."""
	_recognizeObject(recognizer, api.getForegroundObject())


class WaylandDesktopRecogResult(RefreshableRecogResultNVDAObject):
	"""Recognize a Wayland screenshot without assuming screen coordinates."""

	def __init__(self, recognizer, foreground=False, obj=None, geometry=None):
		self._objectGeometry = geometry
		self._captureForeground = foreground
		from threading import Event

		self._captureCancelled = Event()
		self._activationImage = None
		self._activationMapping = ()
		self._activationProperties = ()
		self._activationPending = False
		super().__init__(recognizer, None, obj=obj)

	def _releaseActivationImage(self):
		if self._activationImage is not None:
			self._activationImage.close()
			self._activationImage = None

	def cancel(self):
		self._captureCancelled.set()
		self._releaseActivationImage()
		self._recognitionGeneration += 1
		self.recognizer.cancel()

	def event_loseFocus(self):
		self._captureCancelled.set()
		self._releaseActivationImage()
		super().event_loseFocus()

	def start(self):
		from threading import Thread

		Thread(
			target=self._captureDesktop,
			name="WaylandOCRCapture",
			daemon=True,
		).start()

	def _captureDesktop(self):

		try:
			if self._objectGeometry is not None:
				from linuxPlatform import kwinScreenshot

				_window, windowBounds, objectBounds, pid, caption = self._objectGeometry
				image, metadata, info = kwinScreenshot.captureActiveWindow(
					self._captureCancelled,
					includeDecoration=False,
					withMetadata=True,
				)
				with image:
					if (
						info.get("pid") != pid
						or info.get("caption") != caption
						or info.get("uuid") != metadata.get("windowId")
						or info.get("excludeFromCapture", True)
						or info.get("minimized", True)
					):
						raise RuntimeError("Captured window identity mismatch")
					region = kwinScreenshot.cropObject(image, metadata, windowBounds, objectBounds)
				image = region

			elif self._captureForeground:
				from linuxPlatform import kwinScreenshot

				image = kwinScreenshot.captureActiveWindow(self._captureCancelled)
			else:
				from linuxPlatform import portalScreenCast
				from NVDAState import WritePaths, shouldWriteToDisk

				configDir = WritePaths.configDir if shouldWriteToDisk() else None
				image, mapping, properties = portalScreenCast.captureDesktop(
					self._captureCancelled,
					configDir=configDir,
					withMapping=True,
				)
				queueHandler.queueFunction(
					queueHandler.eventQueue,
					self._rememberActivationImage,
					image.copy(),
					mapping,
					properties,
				)
		except Exception:  # noqa: BLE001
			queueHandler.queueFunction(
				queueHandler.eventQueue,
				self._deliverDesktopResult,
				RuntimeError("Wayland screenshot failed"),
			)
			return

		queueHandler.queueFunction(
			queueHandler.eventQueue,
			self._recognizeDesktopImage,
			image,
		)

	def _rememberActivationImage(self, image, mapping, properties):
		if _activeRecog is not self or self._captureCancelled.is_set():
			image.close()
			return
		self._releaseActivationImage()
		self._activationImage = image
		self._activationMapping = mapping
		self._activationProperties = properties

	def script_activatePosition(self, gesture):
		from threading import Thread

		from linuxPlatform import sessionLock

		if self._captureForeground or self._objectGeometry is not None:
			ui.message(_("Activation is unavailable for window and object OCR on Wayland"))
			return

		if self._activationImage is None:
			super().script_activatePosition(gesture)
			return

		if self._activationPending:
			ui.message(_("Activation already in progress"))
			return

		try:
			if not self.isInForeground or sessionLock.isLocked():
				raise LookupError("Recognition source changed")

			selection = self._selection
			offset = selection._startOffset
			if offset >= selection._getStoryLength():
				raise LookupError("No word at cursor")

			rect = selection._getBoundingRectFromOffset(offset)
			if min(rect.width, rect.height) <= 0:
				raise LookupError("Invalid word bounds")

			bounds = (
				rect.left,
				rect.top,
				rect.left + rect.width,
				rect.top + rect.height,
			)

			image = self._activationImage.copy()
		except Exception:  # noqa: BLE001
			ui.message(_("Unable to activate recognized text"))
			return

		self._activationPending = True
		ui.message(_("Activating recognized text"))

		Thread(
			target=self._activateDesktop,
			args=(image, bounds),
			name="WaylandOCRActivation",
			daemon=True,
		).start()

	def _activateDesktop(self, image, bounds):
		from threading import Event

		from linuxPlatform import portalActivation, sessionLock
		from NVDAState import WritePaths, shouldWriteToDisk

		def validateFocus():
			checked = Event()
			valid = []

			def check():
				try:
					valid.append(
						self.isInForeground
						and not sessionLock.isLocked()
						and not self._captureCancelled.is_set()
						and (
							self._objectGeometry is None
							or _waylandObjectGeometry(self._sourceObject) == self._objectGeometry
						)
					)
				finally:
					checked.set()

			queueHandler.queueFunction(queueHandler.eventQueue, check)

			if not checked.wait(2) or not valid or not valid[0]:
				raise LookupError("Recognition source changed")

		try:
			with image:
				portalActivation.activateDesktop(
					image,
					self._activationMapping,
					self._activationProperties,
					bounds,
					self._captureCancelled,
					WritePaths.configDir if shouldWriteToDisk() else None,
					validateFocus,
				)
		except Exception:  # noqa: BLE001
			queueHandler.queueFunction(
				queueHandler.eventQueue,
				self._finishActivation,
				False,
			)
		else:
			queueHandler.queueFunction(
				queueHandler.eventQueue,
				self._finishActivation,
				True,
			)

	def _finishActivation(self, success):
		self._activationPending = False
		if success:
			self._releaseActivationImage()
			if self.hasFocus:
				self.script_exit(None)
		else:
			ui.message(_("Unable to activate recognized text; try recognizing again"))

	script_activatePosition.__doc__ = RecogResultNVDAObject.script_activatePosition.__doc__

	def _recognizeDesktopImage(self, image):
		from linuxPlatform import sessionLock

		if (
			_activeRecog is not self
			or self._captureCancelled.is_set()
			or sessionLock.isLocked()
			or api.getFocusObject() is not self.parent
		):
			image.close()
			self._deliverDesktopResult(RuntimeError("Recognition source changed"))
			return

		try:
			width, height = image.size
			if width * height > 16_000_000:
				raise ValueError("Screenshot exceeds recognition size limit")

			if self._objectGeometry is not None:
				from PIL import Image

				if _waylandObjectGeometry(self._sourceObject) != self._objectGeometry:
					raise RuntimeError("Recognition source changed")
				factor = self.recognizer.getResizeFactor(width, height)
				if int(width * factor) * int(height * factor) > 16_000_000:
					factor = 1
				self.imageInfo = RecogImageInfo(0, 0, width, height, factor)
				size = (self.imageInfo.recogWidth, self.imageInfo.recogHeight)
				if image.size != size:
					resized = image.resize(size, Image.Resampling.LANCZOS)
					image.close()
					image = resized
			else:
				self.imageInfo = RecogImageInfo(0, 0, width, height, 1)
			self.recognizer.recognize(
				image,
				self.imageInfo,
				lambda result: queueHandler.queueFunction(
					queueHandler.eventQueue,
					self._deliverDesktopResult,
					result,
				),
			)
		except (RuntimeError, ValueError, OSError):
			image.close()
			self._deliverDesktopResult(RuntimeError("Wayland recognition failed"))

	def _deliverDesktopResult(self, result):
		global _activeRecog
		from linuxPlatform import sessionLock

		if _activeRecog is not self:
			return
		if self._captureCancelled.is_set() or sessionLock.isLocked():
			self.cancel()
			_activeRecog = None
			return
		if (
			self._objectGeometry is not None
			and _waylandObjectGeometry(self._sourceObject) != self._objectGeometry
		):
			result = RuntimeError("Recognition source changed")
		if isinstance(result, Exception) or api.getFocusObject() is not self.parent:
			self._releaseActivationImage()
		self._onFirstResult(result)


def _recognizeWayland(recognizer: ContentRecognizer, foreground=False, obj=None):
	"""Start asynchronous Wayland content recognition."""
	global _activeRecog
	from linuxPlatform import sessionLock

	if sessionLock.isLocked():
		# Translators: Reported when OCR is requested while the session is locked.
		ui.message(_("Recognition unavailable while the session is locked"))
		return

	if isinstance(api.getFocusObject(), RecogResultNVDAObject):
		ui.message(_("Already in a content recognition result"))
		return

	if _activeRecog:
		if isinstance(_activeRecog, WaylandDesktopRecogResult):
			_activeRecog.cancel()
		else:
			_activeRecog.recognizer.cancel()

	geometry = None
	if obj is not None:
		if not recognizer.validateObject(obj):
			return
		geometry = _waylandObjectGeometry(obj)
		if geometry is None:
			ui.message(_("Navigator object is not visible in the foreground window"))
			return

	recognizer.allowAutoRefresh = False
	if obj is not None:
		ui.message(_("Recognizing navigator object"))
	elif foreground:
		ui.message(_("Recognizing foreground window"))
	else:
		ui.message(_("Recognizing desktop"))
	_activeRecog = WaylandDesktopRecogResult(
		recognizer=recognizer, foreground=foreground, obj=obj, geometry=geometry
	)
	_activeRecog.start()


def recognizeWaylandDesktop(recognizer: ContentRecognizer):
	"""Recognize the entire Wayland desktop."""
	_recognizeWayland(recognizer)


def recognizeWaylandForeground(recognizer: ContentRecognizer):
	"""Recognize the foreground window on KDE Wayland."""
	_recognizeWayland(recognizer, foreground=True)


def _waylandObjectGeometry(obj):
	"""Resolve and validate object geometry on the main thread."""
	from NVDAObjects.AtSpi import WindowRect

	try:
		foreground = api.getForegroundObject()
		if foreground is None or obj is None:
			return None

		location = obj.location
		windowLocation = foreground.location

		if not isinstance(location, WindowRect) or not isinstance(windowLocation, WindowRect):
			return None

		window = location.window
		if window is None or window != windowLocation.window:
			return None

		if obj.processID != foreground.processID:
			return None

		if controlTypes.State.INVISIBLE in obj.states or controlTypes.State.OFFSCREEN in obj.states:
			return None

		wx, wy, ww, wh = windowLocation
		x, y, width, height = location

		if min(ww, wh, width, height) <= 0:
			return None

		if not (wx <= x < x + width <= wx + ww and wy <= y < y + height <= wy + wh):
			return None

		caption = foreground.name
		if not caption or foreground.processID <= 0:
			return None

		return window, tuple(windowLocation), tuple(location), foreground.processID, caption
	except (RuntimeError, ValueError, TypeError, LookupError, exceptions.CallCancelled):
		return None


def recognizeWaylandNavigator(recognizer: ContentRecognizer):
	"""Recognize a navigator object within the active KDE window."""
	_recognizeWayland(recognizer, obj=api.getNavigatorObject())
