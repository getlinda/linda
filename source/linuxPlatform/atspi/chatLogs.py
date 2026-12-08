"""New messages in a chat program's conversation history, and a buddy's typing notice, spoken as they
arrive, as Orca's chat presenter speaks them (src/orca/chat_presenter.py), though only while the chat
program is the one in front or holds the focus, as for any other application, where Orca's default speaks
them from every application.

Nothing on AT-SPI says that a conversation's history is live. A new message is object:text-changed:insert
on a text of many lines, which is not editable, in a scroll pane, as Orca's Chat.is_chat_room_message
finds one, and here in a page tab as well: a conversation window holds each conversation in a tab, and
Pidgin's other read-only views, its debug window and log viewer among them, are in none. Pidgin 2, through
GTK 2's GAIL, gives one insertion for each message, its sender first ("\\nBuddy: text"), in the
conversation shown and in those in tabs behind it alike.

Pidgin writes the typing notice ("\\nBuddy is typing…") into the same history, in a lighter and smaller
font than any message, and while the buddy pauses puts a blank one in its place. GAIL joins insertions that
follow one another into one, so a notice can come in the same insertion as the message before it; the
font of the inserted text's end tells the notice, and where its run starts, the message before it. That is
read as the insertion is handled, by when the history may have changed again: unless it still holds the
text inserted, the insertion is taken as a message. A notice is spoken each time it comes back, at most
once in TYPING_REPEAT_SECONDS for one conversation, until a message comes into it; the blank one is not
spoken. Removals are not spoken either, the notice's among them.

An application's app module asks for this with its speakChatHistory attribute, as Orca's script for an
application does; it is heard as reportDynamicContentChanges is (issue #155). What a message says is never
logged here: a message the user sent is written into the history as well.
"""

import collections
import time

from logHandler import log

from .client import ROOT_PATH, AppHung, NodeGone

#: Seconds within which a typing notice is not spoken again for the same conversation.
TYPING_REPEAT_SECONDS = 10.0
#: Texts remembered, by key, for whether each is a conversation's history, and conversations for when
#: their typing notice was spoken last.
REMEMBERED_LIMIT = 200
#: Characters spoken at most for one message.
TEXT_LIMIT = 4000
#: The weight of the font of normal text; a typing notice's is lighter.
NORMAL_WEIGHT = 400
#: Ancestors walked at most from a history to the page tab holding it.
DEPTH_LIMIT = 16

#: Whether each text that an insertion came into is a conversation's history, by key.
_histories: collections.OrderedDict[tuple[str, str], bool] = collections.OrderedDict()
#: When a typing notice was spoken last, by the key of the history it was written into.
_typingSpoken: collections.OrderedDict[tuple[str, str], float] = collections.OrderedDict()


def _client():
	from . import client

	return client.client


def _remember(cache: collections.OrderedDict, key, value) -> None:
	cache[key] = value
	cache.move_to_end(key)
	if len(cache) > REMEMBERED_LIMIT:
		cache.popitem(last=False)


def _isInPageTab(node) -> bool:
	c = _client()
	current = node
	for _ in range(DEPTH_LIMIT):
		current = c.parent(current)
		if current is None or current.path == ROOT_PATH:
			return False
		if c.role(current) == "page tab":
			return True
	return False


def _isHistory(node) -> bool:
	"""Whether node is a conversation's history: a text of many lines, which is not editable, in a scroll
	pane, in a page tab. Each text is asked once, the entry a message is typed into among them."""
	known = _histories.get(node.key)
	if known is not None:
		return known
	c = _client()
	states = c.states(node)
	result = (
		"editable" not in states
		and "multi-line" in states
		and c.role(node) == "text"
		and (parent := c.parent(node)) is not None
		and c.role(parent) == "scroll pane"
		and _isInPageTab(parent)
	)
	_remember(_histories, node.key, result)
	return result


def _number(value) -> float | None:
	"""value as a number, which GAIL may write with the decimal comma of the program's locale."""
	if value is None:
		return None
	try:
		return float(value.replace(",", "."))
	except ValueError:
		return None


def _isNoticeFont(attributes: dict[str, str]) -> bool:
	"""Whether text with attributes is in a lighter or smaller font than a message, as a typing notice is,
	as Orca's Chat.is_typing_status_changed_event tells one."""
	weight = _number(attributes.get("weight"))
	scale = _number(attributes.get("scale"))
	return (weight is not None and weight < NORMAL_WEIGHT) or (scale is not None and scale < 1)


def _parts(node, offset: int, inserted: str) -> tuple[str, str]:
	"""The message and the typing notice in the text inserted at offset: the notice is the run at its end
	that is in a notice's font, and the message what comes before it."""
	c = _client()
	end = offset + len(inserted)
	if c.text(node, offset, end) != inserted:
		# The history has changed since, so its fonts no longer tell what was inserted.
		return inserted, ""
	attributes, runStart, _runEnd = c.attributeRun(node, end - 1)
	if not _isNoticeFont(attributes):
		return inserted, ""
	split = max(runStart, offset) - offset
	return inserted[:split], inserted[split:]


def handle(obj, event) -> None:
	"""Speak the message and the typing notice that event says were written into a conversation's history,
	when obj's app module asks for it.

	:param obj: The NVDAObject for the event's source.
	:param event: The raw AT-SPI event, whose data is the text inserted.
	"""
	import config

	eventType, source, offset, _length, inserted = event
	if not eventType.startswith("object:text-changed:insert"):
		return
	if not getattr(getattr(obj, "appModule", None), "speakChatHistory", False):
		return
	if not isinstance(inserted, str) or not inserted.strip():
		return
	if not config.conf["presentation"]["reportDynamicContentChanges"]:
		return
	try:
		if not _isHistory(source):
			return
		message, notice = _parts(source, offset, inserted)
	except (AppHung, NodeGone):
		return
	key = source.key
	if message.strip():
		_typingSpoken.pop(key, None)
		_queue(message, source, "a message")
	if notice.strip():
		now = time.monotonic()
		spoken = _typingSpoken.get(key)
		if spoken is not None and now - spoken < TYPING_REPEAT_SECONDS:
			log.debug(
				f"Chat history of {source.busName}: a typing notice {now - spoken:.1f} s after the last"
			)
			return
		_remember(_typingSpoken, key, now)
		_queue(notice, source, "a typing notice")


def _queue(text: str, node, kind: str) -> None:
	import queueHandler

	# What it says is left out: a message the user sent is written into the history as well.
	log.debug(f"Chat history of {node.busName}: {kind}")
	queueHandler.queueFunction(
		queueHandler.eventQueue,
		_speak,
		" ".join(text.split())[:TEXT_LIMIT],
		node,
	)


def _speak(text: str, node) -> None:
	import api
	import config
	import ui

	from . import handler

	# Asked again as it is spoken, as the setting, a lock or sleep mode may have begun since it was queued.
	if not config.conf["presentation"]["reportDynamicContentChanges"]:
		return
	if handler._isWithheldWhileLocked(node):
		return
	focus = api.getFocusObject()
	if focus is not None and focus.sleepMode == focus.SLEEP_FULL:
		return
	ui.message(text)


def forget() -> None:
	_histories.clear()
	_typingSpoken.clear()
