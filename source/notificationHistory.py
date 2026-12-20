# A part of Linda.
# This file may be used under the terms of the GNU General Public License,
# version 2 or later, as modified by the NVDA license.

"""Desktop notification history."""

from collections import deque
from dataclasses import dataclass
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
	from NVDAObjects import NVDAObject


MAX_NOTIFICATIONS = 100


@dataclass(eq=False)
class NotificationEntry:
	text: str
	timestamp: float
	source: "NVDAObject | None" = None


_history: deque[NotificationEntry] = deque(
	maxlen=MAX_NOTIFICATIONS,
)
_current: NotificationEntry | None = None


def addNotification(
	text: str,
	source: "NVDAObject | None" = None,
) -> None:
	"""Retain a desktop notification for later review."""
	if not text.strip():
		return
	_history.append(
		NotificationEntry(
			text=text,
			timestamp=time.time(),
			source=source,
		),
	)


def addNativeNotification(text, source):
	"""Retain or replace a native desktop notification."""
	if not text.strip():
		return
	for entry in list(_history):
		previous = entry.source
		if (
			getattr(previous, "service", None) is source.service
			and getattr(previous, "owner", None) == source.owner
			and getattr(previous, "nid", None) == source.nid
		):
			entry.text = text
			entry.timestamp = time.time()
			entry.source = source
			return
	addNotification(text, source)


def getNotifications() -> list[NotificationEntry]:
	"""Return notifications in newest-first order."""
	return list(reversed(_history))


def clear() -> None:
	"""Clear the notification history."""
	global _current
	_history.clear()
	_current = None


def formatAge(entry: NotificationEntry) -> str:
	"""Return the elapsed time since a notification arrived."""

	seconds = max(0, int(time.time() - entry.timestamp))

	if seconds < 60:
		return ngettext(
			"%d second ago",
			"%d seconds ago",
			seconds,
		) % seconds

	minutes = seconds // 60
	if minutes < 60:
		return ngettext(
			"%d minute ago",
			"%d minutes ago",
			minutes,
		) % minutes

	hours = minutes // 60
	if hours < 24:
		return ngettext(
			"%d hour ago",
			"%d hours ago",
			hours,
		) % hours

	days = hours // 24
	return ngettext(
		"%d day ago",
		"%d days ago",
		days,
	) % days


def _present(entry: NotificationEntry) -> None:
	import ui

	ui.message(
		"{text}, {age}".format(
			text=entry.text,
			age=formatAge(entry),
		),
	)


def presentLatest() -> None:
	"""Present the most recent notification."""
	global _current
	import ui

	if not _history:
		ui.message(_("No notifications"))
		return

	_current = _history[-1]
	_present(_current)


def presentPrevious() -> None:
	"""Review an older notification."""
	_move(-1)


def presentNext() -> None:
	"""Review a newer notification."""
	_move(1)


def _move(step: int) -> None:
	global _current
	import ui

	entries = list(_history)

	if not entries:
		ui.message(_("No notifications"))
		return

	if _current not in entries:
		presentLatest()
		return

	index = entries.index(_current) + step

	if index < 0:
		ui.message(_("Oldest notification"))
		return

	if index >= len(entries):
		ui.message(_("Newest notification"))
		return

	_current = entries[index]
	_present(_current)


def getActions(entry: NotificationEntry) -> list:
	"""Discover actions still available on a notification."""
	from logHandler import log

	customActions = getattr(
		entry.source, "getNotificationActions", None
	)
	if callable(customActions):
		return customActions()

	actions = []
	stack = [entry.source] if entry.source is not None else []
	visited = set()

	while stack and len(visited) < 64:
		obj = stack.pop()
		if obj is None:
			continue
		try:
			key = obj.node.key
			if key in visited:
				continue
			visited.add(key)

			for index in range(obj.actionCount):
				name = obj.getActionName(index)
				label = obj.name or name
				if not name:
					continue
				if any(
					word in (name + " " + label).lower()
					for word in ("dismiss", "close", "cancel")
				):
					continue
				actions.append((obj, index, label))

			stack.extend(reversed(obj.children))
		except Exception:
			log.debugWarning(
				"Unable to inspect notification action",
				exc_info=True,
			)

	return actions


def activateAction(action: tuple) -> bool:
	"""Invoke an action on a notification that is still available."""
	from logHandler import log

	obj, index, label = action
	try:
		obj.doAction(index)
		return True
	except Exception:
		log.debugWarning(
			"Notification action failed",
			exc_info=True,
		)
		return False
