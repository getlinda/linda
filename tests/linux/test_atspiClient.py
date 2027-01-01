"""AT-SPI event filtering and lazy any_data decoding in Client.listen (issue 70), and where and when
libatspi's proxies are let go of.

Run under the rig:

	nix develop . -c tests/linux/rig python3 -m pytest -q tests/linux/test_atspiClient.py
"""

import gc
import sys
import threading
import types

import harness
import pytest

if str(harness.SOURCE) not in sys.path:
	sys.path.insert(0, str(harness.SOURCE))

from linuxPlatform.atspi import client as atspiClient


class _FakeAccessible:
	def __init__(self, busName: str, path: str) -> None:
		self.app = types.SimpleNamespace(bus_name=busName)
		self.path = path


class _FakeEvent:
	def __init__(
		self,
		eventType: str,
		source: object,
		detail1: int = 0,
		detail2: int = 0,
		*,
		anyData: object = None,
		forbidAnyData: bool = False,
		forbidSource: bool = False,
		anyDataError: Exception | None = None,
	) -> None:
		self.type = eventType
		self._source = source
		self.detail1 = detail1
		self.detail2 = detail2
		self._anyData = anyData
		self._forbidAnyData = forbidAnyData
		self._forbidSource = forbidSource
		self._anyDataError = anyDataError
		self.anyDataRead = False
		self.sourceRead = False

	@property
	def source(self):
		self.sourceRead = True
		if self._forbidSource:
			raise AssertionError(f"source should not be read for {self.type!r}")
		return self._source

	@property
	def any_data(self):
		self.anyDataRead = True
		if self._forbidAnyData:
			raise AssertionError(f"any_data should not be read for {self.type!r}")
		if self._anyDataError is not None:
			raise self._anyDataError
		return self._anyData


def _captureListener(eventTypes: list[str], monkeypatch: pytest.MonkeyPatch):
	captured = {}

	class _FakeListener:
		def __init__(self) -> None:
			self.registered: list[str] = []

		def register(self, eventType: str) -> None:
			self.registered.append(eventType)

	def _newListener(callback):
		captured["onEvent"] = callback
		listener = _FakeListener()
		captured["listener"] = listener
		return listener

	monkeypatch.setattr(atspiClient, "_hasNoBus", False)
	monkeypatch.setattr(atspiClient.Atspi.EventListener, "new", staticmethod(_newListener))
	client = object.__new__(atspiClient.Client)
	client._listener = None
	received: list[tuple] = []
	client.listen(eventTypes, lambda *args: received.append(args))
	return captured["onEvent"], received, captured["listener"]


@pytest.mark.parametrize(
	("eventType", "registered", "expected"),
	[
		("object:state-changed:focused", ("object:state-changed",), True),
		("object:state-changed", ("object:state-changed",), True),
		("object:state-changed-extra", ("object:state-changed",), False),
		("object:children-changed:add", ("object:state-changed", "object:text-changed"), False),
		("object:bounds-changed", ("object:state-changed", "window:activate"), False),
		("focus:", ("focus:",), True),
		("focus:detail", ("focus:",), True),
		("window:activate", ("window:activate",), True),
	],
)
def test_matchesEventTypes(eventType: str, registered: tuple[str, ...], expected: bool) -> None:
	assert atspiClient._matchesEventTypes(eventType, registered) is expected


def test_unregisteredEventsDoNotReadAnyDataOrSource(monkeypatch: pytest.MonkeyPatch) -> None:
	onEvent, received, _listener = _captureListener(["object:state-changed", "window:activate"], monkeypatch)
	source = _FakeAccessible(":1.42", "/org/a11y/atspi/accessible/1")
	for eventType in (
		"object:children-changed:add",
		"object:children-changed:remove",
		"object:bounds-changed",
		"document:load-complete",
		"",
	):
		event = _FakeEvent(eventType, source, forbidAnyData=True, forbidSource=True)
		onEvent(event)
		assert not event.anyDataRead
		assert not event.sourceRead
	assert received == []


def test_registeredEventsWithAnyDataDecodeStringsNodesAndInvalidGValues(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	onEvent, received, _listener = _captureListener(
		[
			"object:active-descendant-changed",
			"object:property-change:accessible-name",
			"object:announcement",
			"object:text-changed",
		],
		monkeypatch,
	)
	source = _FakeAccessible(":1.42", "/org/a11y/atspi/accessible/10")
	child = _FakeAccessible(":1.42", "/org/a11y/atspi/accessible/11")

	monkeypatch.setattr(atspiClient.Atspi, "Accessible", _FakeAccessible)
	onEvent(_FakeEvent("object:active-descendant-changed", source, anyData=child))
	onEvent(_FakeEvent("object:property-change:accessible-name", source, anyData="OK"))
	onEvent(_FakeEvent("object:announcement", source, anyData="Build finished"))
	onEvent(_FakeEvent("object:text-changed:insert:system", source, detail1=0, detail2=1, anyData="x"))
	onEvent(
		_FakeEvent(
			"object:active-descendant-changed",
			source,
			anyDataError=TypeError("Invalid type"),
		),
	)

	assert len(received) == 5
	assert isinstance(received[0][4], atspiClient.Node)
	assert received[0][4].key == (":1.42", "/org/a11y/atspi/accessible/11")
	assert received[1][4] == "OK"
	assert received[2][4] == "Build finished"
	assert received[3][4] == "x"
	assert received[4][4] is None


class _FakeGiCallable:
	"""Callable object (not a plain function) so client.call() prepends node.ref like a GI method."""

	def __init__(self, impl) -> None:
		self._impl = impl

	def __call__(self, *args):
		return self._impl(*args)


def test_interfacesProbesActionBeforeGetInterfaces(monkeypatch: pytest.MonkeyPatch) -> None:
	busName = ":1.hang-iface"
	node = atspiClient.Node(busName, "/org/a11y/atspi/accessible/1", object())
	now = [100.0]
	calls: list[str] = []

	def fakeMonotonic() -> float:
		return now[0]

	def fakeIsAction(ref) -> bool:
		assert ref is node.ref
		calls.append("is_action")
		now[0] += atspiClient.TIMEOUT_MS / 1000.0
		return False

	def fakeGetInterfaces(ref) -> list[str]:
		calls.append("get_interfaces")
		return ["Action", "Text"]

	monkeypatch.setattr(atspiClient.time, "monotonic", fakeMonotonic)
	monkeypatch.setattr(atspiClient, "_hasNoBus", False)
	monkeypatch.setattr(atspiClient.Atspi.Accessible, "is_action", _FakeGiCallable(fakeIsAction))
	monkeypatch.setattr(atspiClient.Atspi.Accessible, "get_interfaces", _FakeGiCallable(fakeGetInterfaces))
	atspiClient._hungSince.pop(busName, None)
	atspiClient._slowAnswers.pop(busName, None)
	try:
		client = object.__new__(atspiClient.Client)
		with pytest.raises(atspiClient.AppHung):
			client.interfaces(node)
		# A timeout on is_action marks the bus hung and aborts before get_interfaces's 14x loop.
		assert calls == ["is_action"]
		assert client.isHung(busName)

		# Once healthy, is_action succeeds and get_interfaces returns the cached interfaces.
		atspiClient._hungSince.pop(busName, None)
		calls.clear()
		monkeypatch.setattr(
			atspiClient.Atspi.Accessible,
			"is_action",
			_FakeGiCallable(lambda ref: calls.append("is_action") or True),
		)
		assert client.interfaces(node) == frozenset({"Action", "Text"})
		assert calls == ["is_action", "get_interfaces"]
	finally:
		atspiClient._hungSince.pop(busName, None)
		atspiClient._consecutiveHangs.pop(busName, None)
		atspiClient._slowAnswers.pop(busName, None)
		atspiClient._lastSlowAnswerAt.pop(busName, None)


def test_greeterActiveForOtherUser(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
	from linuxPlatform import session

	seatsDir = tmp_path / "seats"
	sessionsDir = tmp_path / "sessions"
	seatsDir.mkdir()
	sessionsDir.mkdir()
	monkeypatch.delenv("AT_SPI_BUS_ADDRESS", raising=False)
	monkeypatch.delenv("XDG_SESSION_CLASS", raising=False)
	monkeypatch.delenv("XDG_SESSION_ID", raising=False)
	monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
	session.isGreeter.cache_clear()
	try:
		# Missing seat0/session files fail closed.
		assert not session.greeterActiveForOtherUser(
			uid=1000,
			seatsDir=str(seatsDir),
			sessionsDir=str(sessionsDir),
		)

		(seatsDir / "seat0").write_text("# systemd seat\nACTIVE=c1\n", encoding="utf-8")
		(sessionsDir / "c1").write_text("CLASS=greeter\nUID=112\n", encoding="utf-8")
		assert session.greeterActiveForOtherUser(
			uid=1000,
			seatsDir=str(seatsDir),
			sessionsDir=str(sessionsDir),
		)
		# Running as the greeter user itself is allowed.
		assert not session.greeterActiveForOtherUser(
			uid=112,
			seatsDir=str(seatsDir),
			sessionsDir=str(sessionsDir),
		)

		# Active user session (already logged in) does not trigger the greeter guard.
		(sessionsDir / "c1").write_text("CLASS=user\nUID=1000\n", encoding="utf-8")
		assert not session.greeterActiveForOtherUser(
			uid=1000,
			seatsDir=str(seatsDir),
			sessionsDir=str(sessionsDir),
		)

		# Explicit AT_SPI_BUS_ADDRESS (or running in a greeter session) opts out.
		(sessionsDir / "c1").write_text("CLASS=greeter\nUID=112\n", encoding="utf-8")
		monkeypatch.setenv("AT_SPI_BUS_ADDRESS", "unix:path=/tmp/a11y-bus")
		assert not session.greeterActiveForOtherUser(
			uid=1000,
			seatsDir=str(seatsDir),
			sessionsDir=str(sessionsDir),
		)
	finally:
		session.isGreeter.cache_clear()


def _proxy() -> tuple[atspiClient.Atspi.Accessible, list[int]]:
	"""One of libatspi's proxies, and the thread it is disposed of on, once it is."""
	disposedOn: list[int] = []
	proxy = atspiClient.Atspi.Accessible()
	proxy.weak_ref(lambda: disposedOn.append(threading.get_ident()))
	return proxy, disposedOn


def test_proxyCollectedOnAnotherThreadIsLeftToTheMainThread() -> None:
	"""A node in a cycle of objects, as an NVDAObject is, collected by a thread of NVDA's own: its proxy
	keeps working for whoever else was given it, and is disposed of on the main thread."""
	proxy, disposedOn = _proxy()
	cycle = types.SimpleNamespace(node=atspiClient.Node(":1.5", "/gone", proxy))
	cycle.itself = cycle
	# Referred to only from the cycle, and by its address, as libatspi would give it out again.
	address = id(proxy)
	del proxy, cycle
	collector = threading.Thread(target=gc.collect)
	collector.start()
	collector.join()
	assert disposedOn == []
	(waiting,) = [ref for ref in atspiClient._unreleased if id(ref) == address]
	assert waiting.path is None
	del waiting
	atspiClient.releaseProxies()
	assert disposedOn == [threading.get_ident()]


def test_proxyGoneAsAnErrorIsRaisedLeavesTheErrorAlone() -> None:
	"""libatspi calls the listener as it disposes of a proxy. With an error on its way up, as when one of
	the siblings being gone through is gone, that call failed and took the error's place."""
	heard: list[str] = []
	# Kept for as long as the process, as libatspi keeps the callback.
	listener = atspiClient.Client()
	listener.listen(["object:state-changed"], lambda eventType, *_rest: heard.append(eventType))

	def ask() -> None:
		# The second is only the list's, which goes as the error leaves the loop.
		for node in [atspiClient.Node(":1.5", f"/{i}", atspiClient.Atspi.Accessible()) for i in range(2)]:
			raise atspiClient.NodeGone(node.path)

	try:
		with pytest.raises(atspiClient.NodeGone):
			ask()
		atspiClient.releaseProxies()
		assert not atspiClient._unreleased
		assert heard == []
	finally:
		listener.stopListening(["object:state-changed"])
