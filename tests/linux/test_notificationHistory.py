"""Desktop notification event integration and history privacy."""

from pathlib import Path

import harness
import pytest

CAPTURE = """
from types import SimpleNamespace

import languageHandler

languageHandler.setLanguage("en")

import NVDAHelper  # noqa: F401
import config
import notificationHistory
import ui
from NVDAObjects.AtSpi import DesktopNotification
from appModules.plasmashell import PlasmaNotification
from linuxPlatform import plasmaNotifications, sessionLock

spoken = []
ui.message = spoken.append

locked = False
sessionLock.isLocked = lambda: locked
plasmaNotifications.matchNotification = lambda *args: None

notificationHistory.clear()
DesktopNotification._lastSpoken = None
config.conf["presentation"]["reportHelpBalloons"] = True


def notification(path, text):
	return SimpleNamespace(
		node=SimpleNamespace(key=(":1.10", path)),
		notificationText=text,
		name=text,
		description="",
	)


first = notification("/first", "Backup finished")
DesktopNotification.event_alert(first)
DesktopNotification.event_alert(first)

config.conf["presentation"]["reportHelpBalloons"] = False
silent = notification("/silent", "Silent notification")
DesktopNotification.event_alert(silent)

config.conf["presentation"]["reportHelpBalloons"] = True
plasma = notification("/plasma", "Plasma notification")
PlasmaNotification.event_alert(plasma)
PlasmaNotification.event_alert(plasma)

beforeLock = notificationHistory.getNotifications()

locked = True
duringLock = notificationHistory.getNotifications()

config.conf["presentation"]["reportHelpBalloons"] = False
DesktopNotification.event_alert(
	notification("/locked", "Private locked notification")
)

locked = False

result = {
	"spoken": spoken,
	"beforeLock": [entry.text for entry in beforeLock],
	"duringLock": [entry.text for entry in duringLock],
	"afterLock": [
		entry.text for entry in notificationHistory.getNotifications()
	],
	"plasmaFallback": beforeLock[0].source is plasma,
}
"""


@pytest.mark.rigSession("x11")
def test_notificationCaptureAndLockPrivacy(tmp_path: Path):
	done = harness.runChild(tmp_path, CAPTURE)
	done.assertClean()

	expected = [
		"Plasma notification",
		"Silent notification",
		"Backup finished",
	]

	assert done.value == {
		"spoken": ["Backup finished", "Plasma notification"],
		"beforeLock": expected,
		"duringLock": [],
		"afterLock": expected,
		"plasmaFallback": True,
	}
