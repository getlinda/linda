"""Regression test for issue #147: Writer should not announce "paragraph multi line editable"
on every line when moving through a document with the arrow keys.

A Writer paragraph inside a document text ancestor should:
- have State.MULTILINE and State.EDITABLE discarded
- have an empty roleText (no spoken "paragraph" role)
"""

import harness

SCRIPT = """
import gettext
gettext.NullTranslations().install(names=["pgettext", "npgettext", "ngettext"])

import appModuleHandler
import controlTypes
from dataclasses import dataclass, field
from linuxPlatform.atspi import client as atspiClient
from linuxPlatform.atspi import handler
from linuxPlatform.atspi.client import Node
from NVDAObjects.AtSpi import AtSpi
from appModules.soffice_bin import WriterParagraph


@dataclass
class FakeInfo:
    role: str
    name: str = ""
    toolkit: str = "gtk"
    states: frozenset[str] = frozenset({"enabled", "sensitive", "showing", "visible"})
    interfaces: frozenset[str] = frozenset({"Accessible", "Component"})
    attributes: dict[str, str] = field(default_factory=dict)
    parent: Node | None = None
    children: list[Node] = field(default_factory=list)
    text: str = ""
    caretOffset: int = -1
    tableSize: tuple[int, int] = (0, 0)
    cells: dict[tuple[int, int], Node] = field(default_factory=dict)
    columnHeaders: dict[int, str] = field(default_factory=dict)
    cellPos: tuple[int, int] = (-1, -1)
    cellTable: Node | None = None
    selectedCount: int = 0


class FakeClient:
    def __init__(self) -> None:
        self.nodes: dict[Node, FakeInfo] = {}
        self._apps: list[Node] = []

    def add(self, path: str, info: FakeInfo) -> Node:
        node = Node(":1.99", path, None)
        self.nodes[node] = info
        if info.role == "application":
            self._apps.append(node)
        if info.parent is not None:
            self.nodes[info.parent].children.append(node)
        return node

    def applications(self) -> list[Node]:
        return list(self._apps)

    def isHung(self, busName: str) -> bool:
        return False

    def role(self, node: Node) -> str:
        return self.nodes[node].role

    def name(self, node: Node) -> str:
        return self.nodes[node].name

    def description(self, node: Node) -> str:
        return ""

    def toolkit(self, node: Node) -> str:
        return self.nodes[node].toolkit

    def accessibleId(self, node: Node) -> str:
        return ""

    def states(self, node: Node) -> frozenset[str]:
        return self.nodes[node].states

    def interfaces(self, node: Node) -> frozenset[str]:
        return self.nodes[node].interfaces

    def attributes(self, node: Node) -> dict[str, str]:
        return self.nodes[node].attributes

    def relations(self, node: Node) -> list:
        return []

    def parent(self, node: Node) -> Node | None:
        return self.nodes[node].parent

    def children(self, node: Node) -> list[Node]:
        return list(self.nodes[node].children)

    def childCount(self, node: Node) -> int:
        return len(self.nodes[node].children)

    def childAt(self, node: Node, index: int) -> Node | None:
        kids = self.nodes[node].children
        return kids[index] if 0 <= index < len(kids) else None

    def indexInParent(self, node: Node) -> int:
        parent = self.nodes[node].parent
        if parent is None:
            return -1
        kids = self.nodes[parent].children
        return kids.index(node) if node in kids else -1

    def tableSize(self, node: Node) -> tuple[int, int]:
        return self.nodes[node].tableSize

    def cellAt(self, node: Node, row: int, column: int) -> Node | None:
        return self.nodes[node].cells.get((row, column))

    def cellPosition(self, node: Node) -> tuple[int, int]:
        return self.nodes[node].cellPos

    def cellTable(self, node: Node) -> Node | None:
        return self.nodes[node].cellTable

    def columnHeader(self, node: Node, column: int) -> str:
        return self.nodes[node].columnHeaders.get(column, "")

    def columnHeaderNames(self, node: Node) -> list[str]:
        return []

    def selectedCount(self, node: Node) -> int:
        return self.nodes[node].selectedCount

    def processID(self, node: Node) -> int:
        import os

        return os.getpid()

    def text(self, node: Node, start: int = 0, end: int = -1) -> str:
        t = self.nodes[node].text
        return t[start:] if end < 0 else t[start:end]

    def characterCount(self, node: Node) -> int:
        return len(self.nodes[node].text)

    def caretOffset(self, node: Node) -> int:
        return self.nodes[node].caretOffset

    def selections(self, node: Node) -> list[tuple[int, int]]:
        return []

    def stringAtOffset(self, node: Node, offset: int, granularity: str) -> tuple[int, int, str]:
        t = self.nodes[node].text
        return (0, len(t), t)

    def textAttributes(self, node: Node, offset: int) -> tuple[int, int, dict[str, str]]:
        t = self.nodes[node].text
        return (0, len(t), {})

    def defaultTextAttributes(self, node: Node) -> dict[str, str]:
        return {}

    def extents(self, node: Node):
        return (0, 0, 100, 20)


app = FakeClient()
app.add("/app", FakeInfo(role="application", name="soffice.bin"))
frame = app.add("/frame", FakeInfo(role="frame", name="Untitled 1 - LibreOffice Writer"))
doc = app.add("/doc", FakeInfo(role="document text", name="Untitled 1", parent=frame))
para = app.add("/doc/para1", FakeInfo(role="paragraph", name="", parent=doc))

atspiClient.client = app
handler.registerObject = lambda obj: None
handler.desktopNode = lambda: Node(":1.0", "/org/a11y/atspi/accessible/root", None)
handler.getObject = lambda node: AtSpi(node=node)

paraObj = handler.getObject(para)
paraObj.__class__ = WriterParagraph

result = {
    "hasMultiLine": controlTypes.State.MULTILINE in paraObj.states,
    "hasEditable": controlTypes.State.EDITABLE in paraObj.states,
    "roleText": paraObj.roleText,
}
"""


def test_writerParagraph(tmp_path):
	result = harness.runChild(tmp_path, SCRIPT, timeout=30)

	assert result.value is not None, result.error
	value = result.value

	assert value["hasMultiLine"] is False, value
	assert value["hasEditable"] is False, value
	assert value["roleText"] == "", value
