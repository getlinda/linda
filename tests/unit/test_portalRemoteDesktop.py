"""Tests for user-authorized Wayland pointer synthesis."""

import unittest
from threading import Event
from unittest.mock import Mock, patch

from gi.repository import GLib
from linuxPlatform import portalRemoteDesktop as portal
from linuxPlatform import sessionLock

HANDLE = "/org/freedesktop/portal/desktop/session/test/pointer"


class TestRemoteDesktop(unittest.TestCase):
	def setUp(self):
		self.cancelled = Event()
		self.session = portal.RemoteDesktopSession(self.cancelled)
		self.session._request = Mock(
			side_effect=[{"session_handle": HANDLE}, {}, {"devices": 2}],
		)
		self.session._call = Mock()
		lock = patch.object(sessionLock, "isLocked", return_value=False)
		self.locked = lock.start()
		self.addCleanup(lock.stop)

	def testPointerOnlyAuthorization(self):
		self.session.start()
		self.assertTrue(self.session.authorized)
		requests = self.session._request.call_args_list
		self.assertEqual(
			[call.args[0] for call in requests],
			["CreateSession", "SelectDevices", "Start"],
		)
		options = requests[1].args[3]
		self.assertEqual(set(options), {"types"})
		self.assertEqual(options["types"].unpack(), 2)
		self.session._call.assert_not_called()

	def testDeniedPointerCapability(self):
		self.session._request.side_effect = [
			{"session_handle": HANDLE},
			{},
			{"devices": 0},
		]
		with self.assertRaises(RuntimeError):
			self.session.start()
		self.assertFalse(self.session.authorized)
		self.assertIsNone(self.session.session)
		self.assertEqual(self.session._call.call_args.args[1], "Close")

	def testUnexpectedKeyboardAccess(self):
		self.session._request.side_effect = [
			{"session_handle": HANDLE},
			{},
			{"devices": 3},
		]
		with self.assertRaises(RuntimeError):
			self.session.start()
		self.assertFalse(self.session.authorized)

	def testRelativeMotion(self):
		self.session.start()
		self.session.moveRelative(10, -20)
		args = self.session._call.call_args.args
		self.assertEqual(args[1], "NotifyPointerMotion")
		self.assertEqual(args[2].unpack(), (HANDLE, {}, 10.0, -20.0))

	def testInvalidMotion(self):
		self.session.start()
		with self.assertRaises(ValueError):
			self.session.moveRelative(float("nan"), 10)
		self.session._call.assert_not_called()

	def testClick(self):
		self.session.start()
		self.session.click(portal.BTN_LEFT)
		calls = self.session._call.call_args_list
		self.assertEqual(
			[call.args[2].unpack()[-1] for call in calls],
			[1, 0],
		)

	def testReleaseAfterFailedPress(self):
		self.session.start()
		self.session._call.side_effect = [GLib.Error("Failed"), None]
		with self.assertRaises(GLib.Error):
			self.session.click(portal.BTN_RIGHT)
		calls = self.session._call.call_args_list
		self.assertEqual(
			[call.args[2].unpack()[-1] for call in calls],
			[1, 0],
		)

	def testLockedSession(self):
		self.session.start()
		self.locked.return_value = True
		with self.assertRaises(RuntimeError):
			self.session.click(portal.BTN_LEFT)
		self.session._call.assert_not_called()

	def testCancelledSession(self):
		self.session.start()
		self.cancelled.set()
		with self.assertRaises(RuntimeError):
			self.session.moveRelative(10, 10)
		self.session._call.assert_not_called()

	def testCloseRevokesAccess(self):
		self.session.start()
		self.session.close()
		self.assertFalse(self.session.authorized)
		self.assertIsNone(self.session.session)
		with self.assertRaises(RuntimeError):
			self.session.click(portal.BTN_LEFT)


class TestController(unittest.TestCase):
	def setUp(self):
		from queue import Queue

		self.events = Queue()
		self.session = Mock()
		self.session.__enter__ = Mock(return_value=self.session)
		self.session.__exit__ = Mock(return_value=False)
		self.sample = portal.waylandPointer.PointerSample(1234, 10, 20)
		self.destination = portal.waylandPointer.PointerSample(1234, 30, 40)

		lock = patch.object(sessionLock, "isLocked", return_value=False)
		self.locked = lock.start()
		self.addCleanup(lock.stop)

		query = patch.object(
			portal.waylandPointer,
			"queryPointer",
			return_value=self.sample,
		)
		self.query = query.start()
		self.addCleanup(query.stop)

	def startController(self, idleTimeout=60.0):
		controller = portal.Controller(
			self.events.put,
			idleTimeout=idleTimeout,
			sessionFactory=Mock(return_value=self.session),
		)
		controller.start()
		self.addCleanup(controller.stop)
		return controller

	def testAuthorizationDoesNotGenerateInput(self):
		controller = self.startController()
		self.assertEqual(self.events.get(timeout=2), "authorized")
		self.assertEqual(controller.state, "ready")
		self.session.click.assert_not_called()
		self.session.moveRelative.assert_not_called()

	def testAuthorizedClick(self):
		controller = self.startController()
		self.assertEqual(self.events.get(timeout=2), "authorized")
		request = portal.ClickRequest(self.sample, portal.BTN_LEFT)
		self.assertTrue(controller.submit(request))
		self.assertEqual(self.events.get(timeout=2), "clicked")
		self.session.click.assert_called_once_with(portal.BTN_LEFT)

	def testStalePointerRefusesClick(self):
		controller = self.startController()
		self.assertEqual(self.events.get(timeout=2), "authorized")
		self.query.return_value = self.destination
		request = portal.ClickRequest(self.sample, portal.BTN_LEFT)
		self.assertTrue(controller.submit(request))
		self.assertEqual(self.events.get(timeout=2), "stale")
		self.session.click.assert_not_called()

	def testVerifiedMovement(self):
		controller = self.startController()
		self.assertEqual(self.events.get(timeout=2), "authorized")
		self.query.side_effect = [self.sample, self.destination]
		request = portal.MoveRequest(self.sample, self.destination, 20, 20)
		self.assertTrue(controller.submit(request))
		self.assertEqual(self.events.get(timeout=2), "moved")
		self.session.moveRelative.assert_called_once_with(20, 20)

	def testNoRequestsDuringAuthorization(self):
		allow = Event()
		self.session.start.side_effect = lambda: allow.wait(1)
		controller = self.startController()
		request = portal.ClickRequest(self.sample, portal.BTN_LEFT)
		self.assertFalse(controller.submit(request))
		allow.set()
		self.assertEqual(self.events.get(timeout=2), "authorized")
		self.session.click.assert_not_called()

	def testIdleSessionCloses(self):
		controller = self.startController(idleTimeout=0.05)
		self.assertEqual(self.events.get(timeout=2), "authorized")
		controller._thread.join(timeout=2)
		self.assertEqual(controller.state, "closed")
		self.session.__exit__.assert_called_once()


class TestDeferredRouting(unittest.TestCase):
	def testDeferredVerifiedMovement(self):
		from unittest.mock import Mock, patch

		from linuxPlatform import portalRemoteDesktop as remote
		from linuxPlatform.waylandPointer import PointerSample

		controller = remote.Controller(Mock())
		session = Mock()
		initial = PointerSample(1234, 10, 20)
		target = PointerSample(5678, 30, 40)
		prepare = Mock(return_value=(target, 200, 300))
		request = remote.DeferredMoveRequest(initial, prepare)

		with (
			patch.object(remote.sessionLock, "isLocked", return_value=False),
			patch.object(
				remote.waylandPointer,
				"queryPointer",
				side_effect=[initial, initial, target],
			),
		):
			self.assertEqual(controller._execute(session, request), "moved")
		session.moveRelative.assert_called_once_with(200, 300)
		session.click.assert_not_called()

	def testPointerChangesDuringGeometryLookup(self):
		from unittest.mock import Mock, patch

		from linuxPlatform import portalRemoteDesktop as remote
		from linuxPlatform.waylandPointer import PointerSample

		controller = remote.Controller(Mock())
		session = Mock()
		initial = PointerSample(1234, 10, 20)
		target = PointerSample(5678, 30, 40)
		moved = PointerSample(1234, 11, 20)
		request = remote.DeferredMoveRequest(
			initial,
			Mock(return_value=(target, 200, 300)),
		)

		with (
			patch.object(remote.sessionLock, "isLocked", return_value=False),
			patch.object(
				remote.waylandPointer,
				"queryPointer",
				side_effect=[initial, moved],
			),
		):
			self.assertEqual(controller._execute(session, request), "stale")
		session.moveRelative.assert_not_called()
		session.click.assert_not_called()
