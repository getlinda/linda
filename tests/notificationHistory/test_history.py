"""Standalone notification history regression tests."""

import builtins
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / "source")
)

builtins._ = lambda text: text
builtins.ngettext = lambda one, many, n: one if n == 1 else many

logger = types.ModuleType("logHandler")
logger.log = Mock()
sys.modules["logHandler"] = logger

ui = types.ModuleType("ui")
ui.message = Mock()
sys.modules["ui"] = ui

import notificationHistory as history
from linuxPlatform import plasmaNotifications as plasma


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.lock = patch.object(
            history, "isLocked", return_value=False
        )
        self.lock.start()
        self.addCleanup(self.lock.stop)
        history.clear()

    def test_empty_history(self):
        self.assertEqual(history.getNotifications(), [])

    def test_blank_notification(self):
        history.addNotification("   ")
        self.assertEqual(history.getNotifications(), [])

    def test_newest_first(self):
        history.addNotification("First")
        history.addNotification("Second")
        self.assertEqual(
            [e.text for e in history.getNotifications()],
            ["Second", "First"],
        )

    def test_capacity(self):
        for n in range(105):
            history.addNotification(str(n))
        entries = history.getNotifications()
        self.assertEqual(len(entries), 100)
        self.assertEqual(entries[0].text, "104")
        self.assertEqual(entries[-1].text, "5")

    def test_clear(self):
        history.addNotification("Test")
        history.clear()
        self.assertEqual(history.getNotifications(), [])

    def test_locked_history(self):
        history.addNotification("Private")
        with patch.object(history, "isLocked", return_value=True):
            history.addNotification("Locked")
            self.assertEqual(history.getNotifications(), [])
            self.assertFalse(
                history.activateAction((Mock(), 0, "Test"))
            )
        self.assertEqual(
            [e.text for e in history.getNotifications()],
            ["Private"],
        )

    def test_custom_actions(self):
        source = Mock()
        source.getNotificationActions.return_value = [
            (source, "accept", "Accept")
        ]
        history.addNotification("Test", source)
        actions = history.getActions(
            history.getNotifications()[0]
        )
        self.assertEqual(actions[0][2], "Accept")
        self.assertTrue(history.activateAction(actions[0]))
        source.doAction.assert_called_once_with("accept")


class PlasmaTests(unittest.TestCase):
    def setUp(self):
        self.service = types.SimpleNamespace(
            active=True,
            owner=":1.1",
            records={},
            recordsLock=threading.RLock(),
            invoke=Mock(),
        )
        self.servicePatch = patch.object(
            plasma, "_service", self.service
        )
        self.lockPatch = patch.object(
            plasma, "_locked", return_value=False
        )
        self.servicePatch.start()
        self.lockPatch.start()
        self.addCleanup(self.servicePatch.stop)
        self.addCleanup(self.lockPatch.stop)

    def record(self, nid=1):
        record = plasma.NativeNotification(
            self.service,
            self.service.owner,
            nid,
            ["accept", "Accept", "reject", "Reject"],
            {"desktop-entry": "thunderbird"},
        )
        record.title = "Test"
        record.description = "Message from Bear Rescue"
        self.service.records[nid] = record
        return record

    def test_unique_match(self):
        record = self.record()
        self.assertIs(
            plasma.matchNotification(
                "Test", "Message  from Bear Rescue"
            ),
            record,
        )

    def test_no_match(self):
        self.record()
        self.assertIsNone(
            plasma.matchNotification("Other", "Message")
        )

    def test_ambiguous_match(self):
        self.record(1)
        self.record(2)
        self.assertIsNone(
            plasma.matchNotification(
                "Test", "Message from Bear Rescue"
            )
        )

    def test_already_matched(self):
        self.record().matched = True
        self.assertIsNone(
            plasma.matchNotification(
                "Test", "Message from Bear Rescue"
            )
        )

    def test_old_record(self):
        self.record().received = time.monotonic() - 60
        self.assertIsNone(
            plasma.matchNotification(
                "Test", "Message from Bear Rescue"
            )
        )

    def test_native_actions(self):
        record = self.record()
        self.assertEqual(
            [a[2] for a in record.getNotificationActions()],
            ["Accept", "Reject", "Configure"],
        )
        record.doAction("accept")
        self.service.invoke.assert_called_once_with(
            record, "accept"
        )

    def test_closed_notification(self):
        record = self.record()
        record.closed = True
        self.assertEqual(
            [a[2] for a in record.getNotificationActions()],
            ["Configure"],
        )
        with self.assertRaises(RuntimeError):
            record.doAction("accept")

    def test_locked_notification(self):
        record = self.record()
        with patch.object(plasma, "_locked", return_value=True):
            self.assertEqual(record.getNotificationActions(), [])
            with self.assertRaises(RuntimeError):
                record.doAction("accept")

    def test_markup(self):
        self.assertEqual(
            plasma.plainText("<b>Hello</b><br>World"),
            "Hello World",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
