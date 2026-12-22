"""Tests for the Wayland pointer locator."""

import unittest
from unittest.mock import Mock, patch

from gi.repository import Gio, GLib
from linuxPlatform import waylandPointer as pointer


def makeReply(pid=1234, x=150.5, y=240.25):
	metadata = {}
	if pid is not None:
		metadata["pid"] = GLib.Variant("i", pid)
	return GLib.Variant("(a{sv}dd)", (metadata, x, y))


class TestPointerLocator(unittest.TestCase):
	def testValidPosition(self):
		self.assertEqual(
			pointer.decodePointer(makeReply()),
			pointer.PointerSample(1234, 150.5, 240.25),
		)

	def testMissingProcess(self):
		self.assertIsNone(pointer.decodePointer(makeReply(pid=None)))

	def testInvalidProcess(self):
		for pid in (0, -1):
			with self.subTest(pid=pid):
				self.assertIsNone(pointer.decodePointer(makeReply(pid=pid)))

	def testInvalidCoordinates(self):
		for value in (float("nan"), float("inf"), float("-inf")):
			with self.subTest(value=value):
				self.assertIsNone(pointer.decodePointer(makeReply(x=value)))

	def testQuery(self):
		bus = Mock()
		bus.call_sync.return_value = makeReply()
		with patch.object(pointer, "_isLocked", return_value=False):
			self.assertEqual(
				pointer.queryPointer(bus),
				pointer.PointerSample(1234, 150.5, 240.25),
			)
		args = bus.call_sync.call_args.args
		self.assertEqual(args[3], "QueryPointer")
		self.assertEqual(args[6], Gio.DBusCallFlags.NO_AUTO_START)
		self.assertEqual(args[7], 250)

	def testUnavailableService(self):
		bus = Mock()
		bus.call_sync.side_effect = GLib.Error("Service unavailable")
		with patch.object(pointer, "_isLocked", return_value=False):
			self.assertIsNone(pointer.queryPointer(bus))

	def testLockedSession(self):
		bus = Mock()
		with patch.object(pointer, "_isLocked", return_value=True):
			self.assertIsNone(pointer.queryPointer(bus))
		bus.call_sync.assert_not_called()

	def testSessionLockedDuringQuery(self):
		bus = Mock()
		bus.call_sync.return_value = makeReply()
		with patch.object(pointer, "_isLocked", side_effect=[False, True]):
			self.assertIsNone(pointer.queryPointer(bus))


class TestWindowResolution(unittest.TestCase):
	def setUp(self):
		from types import SimpleNamespace

		self.app = SimpleNamespace(busName=":1.2", path="/app")
		self.first = SimpleNamespace(busName=":1.2", path="/first")
		self.second = SimpleNamespace(busName=":1.2", path="/second")
		self.client = Mock()
		self.client.isHung.return_value = False
		self.client.processID.return_value = 1234
		self.client.children.return_value = [self.first, self.second]
		self.client.states.return_value = {"visible", "showing"}
		self.client.extents.return_value = (100, 200, 500, 400)

	def resolve(self, sample):
		return pointer.resolveWindow(sample, self.client, [self.app])

	def testExactWindowWithoutPid(self):
		reply = GLib.Variant(
			"(a{sv}dd)",
			(
				{
					"app-dbus-name": GLib.Variant("s", ":1.2"),
					"toplevel-object-path": GLib.Variant("o", "/second"),
				},
				20.0,
				30.0,
			),
		)
		sample = pointer.decodePointer(reply)
		self.assertEqual(self.resolve(sample), (self.second, 20.0, 30.0))

	def testExactWindowWrongPid(self):
		sample = pointer.PointerSample(4321, 20, 30, ":1.2", "/second")
		self.assertIsNone(self.resolve(sample))

	def testAmbiguousProcess(self):
		sample = pointer.PointerSample(1234, 150, 250)
		self.assertIsNone(self.resolve(sample))

	def testProcessRelativeCoordinates(self):
		self.client.children.return_value = [self.first]
		sample = pointer.PointerSample(1234, 150, 250)
		self.assertEqual(self.resolve(sample), (self.first, 50, 50))

	def testHiddenWindow(self):
		self.client.states.return_value = {"visible"}
		sample = pointer.PointerSample(1234, 20, 30, ":1.2", "/second")
		self.assertIsNone(self.resolve(sample))

	def testDifferentProcess(self):
		sample = pointer.PointerSample(4321, 150, 250)
		self.assertIsNone(self.resolve(sample))

	def testIncompleteIdentity(self):
		reply = GLib.Variant(
			"(a{sv}dd)",
			(
				{"app-dbus-name": GLib.Variant("s", ":1.2")},
				20.0,
				30.0,
			),
		)
		self.assertIsNone(pointer.decodePointer(reply))

	def testExactOutsideWindow(self):
		sample = pointer.PointerSample(1234, 600, 30, ":1.2", "/second")
		self.assertIsNone(self.resolve(sample))

	def testHitTestDescendant(self):
		self.client.topLevel.return_value = self.first
		self.client.accessibleAtPoint.side_effect = [self.second, None]
		sample = pointer.PointerSample(1234, 20, 30, ":1.2", "/first")
		self.assertEqual(
			pointer.hitTest(sample, self.client, [self.app]),
			(self.second, 120, 230),
		)

	def testHitTestDifferentWindow(self):
		self.client.topLevel.return_value = self.second
		self.client.accessibleAtPoint.return_value = self.second
		sample = pointer.PointerSample(1234, 20, 30, ":1.2", "/first")
		self.assertIsNone(pointer.hitTest(sample, self.client, [self.app]))

	def testHitTestCycle(self):
		self.client.topLevel.return_value = self.first
		self.client.accessibleAtPoint.side_effect = [self.second, self.first]
		sample = pointer.PointerSample(1234, 20, 30, ":1.2", "/first")
		self.assertIsNone(pointer.hitTest(sample, self.client, [self.app]))

	def testHitTestDifferentCoordinateSpace(self):
		self.client.topLevel.return_value = self.first
		self.client.accessibleAtPoint.return_value = self.second
		self.client.coordinateType.side_effect = [0, 1]
		sample = pointer.PointerSample(1234, 20, 30, ":1.2", "/first")
		self.assertIsNone(pointer.hitTest(sample, self.client, [self.app]))


class TestPointerWatcher(unittest.TestCase):
	def setUp(self):
		self.notify = Mock()
		self.watcher = pointer.Watcher(self.notify)
		self.first = pointer.PointerSample(1234, 10, 20)
		self.second = pointer.PointerSample(1234, 30, 40)
		self.third = pointer.PointerSample(1234, 50, 60)

	def testInitialPositionDoesNotSpeak(self):
		self.watcher._record(self.first)
		self.notify.assert_not_called()
		self.assertIsNone(self.watcher.takeLatest())

	def testStationaryPointerDoesNotSpeak(self):
		self.watcher._record(self.first)
		self.watcher._record(self.first)
		self.notify.assert_not_called()

	def testRapidMovementCoalesced(self):
		self.watcher._record(self.first)
		self.watcher._record(self.second)
		self.watcher._record(self.third)
		self.assertEqual(self.watcher.takeLatest(), self.third)
		self.assertIsNone(self.watcher.takeLatest())

	def testInvalidTargetClearsPendingMovement(self):
		self.watcher._record(self.first)
		self.watcher._record(self.second)
		self.watcher._record(None)
		self.assertIsNone(self.watcher.takeLatest())

	def testApplicationChangeCountsAsMovement(self):
		self.watcher._record(self.first)
		other = pointer.PointerSample(4321, 10, 20)
		self.watcher._record(other)
		self.assertEqual(self.watcher.takeLatest(), other)


class TestAudioCoordinates(unittest.TestCase):
	def setUp(self):
		self.client = Mock()
		self.node = object()
		self.window = object()
		self.client.topLevel.return_value = self.window
		self.client.extents.return_value = (100, 200, 500, 400)

	def testWindowRelativePosition(self):
		self.assertEqual(
			pointer.windowRelativePosition(self.client, self.node, 150, 250),
			(50, 50, 500, 400),
		)

	def testOutsideWindow(self):
		self.assertIsNone(
			pointer.windowRelativePosition(self.client, self.node, 99, 250),
		)

	def testUnknownWindow(self):
		self.client.topLevel.return_value = None
		self.assertIsNone(
			pointer.windowRelativePosition(self.client, self.node, 150, 250),
		)

	def testDifferentCoordinateSpaces(self):
		self.client.coordinateType.side_effect = [0, 1]
		self.assertIsNone(
			pointer.windowRelativePosition(self.client, self.node, 150, 250),
		)


class TestRoutingPlan(unittest.TestCase):
	def setUp(self):
		from types import SimpleNamespace

		self.app = SimpleNamespace(busName=":1.2", path="/app")
		self.window = SimpleNamespace(busName=":1.2", path="/window")
		self.target = SimpleNamespace(busName=":1.2", path="/target")
		self.client = Mock()
		self.client.isHung.return_value = False
		self.client.processID.return_value = 1234
		self.client.children.return_value = [self.window]
		self.client.states.return_value = {"visible", "showing"}
		self.client.topLevel.return_value = self.window
		self.client.extents.side_effect = lambda node: (
			(100, 200, 500, 400) if node == self.window else (200, 300, 40, 20)
		)
		self.client.accessibleAtPoint.side_effect = [self.target, None]

	def testExactWindowRoute(self):
		sample = pointer.PointerSample(1234, 20, 30, ":1.2", "/window")
		result = pointer.routePlan(sample, self.client, [self.app], self.target)
		self.assertEqual(
			result,
			(pointer.PointerSample(1234, 120, 110, ":1.2", "/window"), 100, 80),
		)

	def testProcessRelativeRoute(self):
		sample = pointer.PointerSample(1234, 120, 230)
		result = pointer.routePlan(sample, self.client, [self.app], self.target)
		self.assertEqual(
			result,
			(pointer.PointerSample(1234, 220, 310), 100, 80),
		)

	def testDifferentWindow(self):
		from types import SimpleNamespace

		self.client.topLevel.return_value = SimpleNamespace(busName=":1.2", path="/different")
		sample = pointer.PointerSample(1234, 120, 230)
		self.assertIsNone(pointer.routePlan(sample, self.client, [self.app], self.target))

	def testHiddenObject(self):
		self.client.states.side_effect = lambda node: (
			{"visible", "showing"} if node != self.target else {"visible"}
		)
		sample = pointer.PointerSample(1234, 120, 230)
		self.assertIsNone(pointer.routePlan(sample, self.client, [self.app], self.target))

	def testReviewPositionRoute(self):
		sample = pointer.PointerSample(1234, 20, 30, ":1.2", "/window")
		result = pointer.routePlan(
			sample,
			self.client,
			[self.app],
			self.target,
			point=(205, 305),
		)
		self.assertEqual(
			result,
			(pointer.PointerSample(1234, 105, 105, ":1.2", "/window"), 85, 75),
		)

	def testReviewPositionOutsideTarget(self):
		sample = pointer.PointerSample(1234, 20, 30, ":1.2", "/window")
		result = pointer.routePlan(
			sample,
			self.client,
			[self.app],
			self.target,
			point=(900, 900),
		)
		self.assertEqual(
			result,
			(pointer.PointerSample(1234, 120, 110, ":1.2", "/window"), 100, 80),
		)


class TestSignalObserver(unittest.TestCase):
	def testStationaryPointerDoesNotCauseRepeatedQueries(self):
		context = Mock()
		context.pending.return_value = False
		bus = Mock()
		callbacks = {}

		def subscribe(*args):
			callbacks[args[2]] = args[6]
			return len(callbacks)

		bus.signal_subscribe.side_effect = subscribe
		notify = Mock()
		watcher = pointer.Watcher(notify)
		ticks = 0

		def wait(_delay):
			nonlocal ticks
			ticks += 1
			if ticks == 2:
				callbacks["PointerPositionChanged"]()
			elif ticks == 5:
				watcher._stopping.set()

		first = pointer.PointerSample(1234, 10, 20)
		second = pointer.PointerSample(1234, 30, 40)

		with (
			patch.object(pointer.GLib.MainContext, "new", return_value=context),
			patch.object(pointer.Gio, "bus_get_sync", return_value=bus),
			patch.object(pointer, "_isLocked", return_value=False),
			patch.object(pointer, "queryPointer", side_effect=[first, second]) as query,
			patch.object(watcher._stopping, "wait", side_effect=wait),
		):
			watcher._run()

		self.assertEqual(query.call_count, 2)
		notify.assert_called_once()
		self.assertEqual(watcher.takeLatest(), second)
		self.assertEqual(bus.signal_unsubscribe.call_count, 2)
		context.pop_thread_default.assert_called_once()


class TestCrossWindowTarget(unittest.TestCase):
	def setUp(self):
		from types import SimpleNamespace

		self.app = SimpleNamespace(busName=":1.2", path="/app")
		self.window = SimpleNamespace(busName=":1.2", path="/window")
		self.target = SimpleNamespace(busName=":1.2", path="/target")
		self.client = Mock()
		self.client.isHung.return_value = False
		self.client.processID.return_value = 1234
		self.client.children.return_value = [self.window]
		self.client.states.return_value = {"visible", "showing"}
		self.client.topLevel.return_value = self.window
		self.client.name.return_value = "Target"
		self.client.extents.side_effect = lambda node: (
			(0, 0, 500, 400) if node == self.window else (100, 100, 40, 20)
		)
		self.client.windowExtents.side_effect = self.client.extents.side_effect
		self.client.accessibleAtPoint.side_effect = [self.target, None]
		self.sample = pointer.PointerSample(5678, 30, 40)

	def testVerifiedTarget(self):
		self.assertEqual(
			pointer.crossWindowTarget(
				self.sample,
				self.client,
				[self.app],
				self.target,
			),
			pointer.WindowTarget(1234, "Target", 500, 400, 120, 110),
		)

	def testUncertainCoordinates(self):
		self.client.windowExtents.side_effect = None
		self.client.windowExtents.return_value = (20, 30, 500, 400)
		self.assertIsNone(
			pointer.crossWindowTarget(
				self.sample,
				self.client,
				[self.app],
				self.target,
			),
		)

	def testAmbiguousApplicationWindows(self):
		self.client.children.return_value.append(Mock())
		self.assertIsNone(
			pointer.crossWindowTarget(
				self.sample,
				self.client,
				[self.app],
				self.target,
			),
		)
