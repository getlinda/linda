"""The focus on a link or button in a cell of an ARIA grid, as a game in Steam's Big Picture library is: a
cell with the same name, which the browser takes from its contents, is not said before it, unless there
is more to say of the cell than its place.

LINDA_RIG_WM=marco nix develop . -c tests/linux/rig python3 -m pytest -q tests/linux/test_webGridCells.py
"""

import time
from pathlib import Path

import chromiumSession
import pytest
import webSession
from desktopSession import DesktopSession
from webSteps import SETTLE, STARTUP_BOUND

#: Seconds from the browser's window to the first link being said.
STARTED_BOUND = 15.0


@pytest.mark.parametrize("browser", ["chromium", "firefox"])
def test_cellNamedAsItsLinkIsNotSaid(tmp_path: Path, browser: str) -> None:
	webSession.requireBrowseLibraries()
	start = chromiumSession.startChromium if browser == "chromium" else webSession.startFirefox
	with DesktopSession(tmp_path / "desktop") as desktop:
		if browser == "chromium":
			chromiumSession.clearAccessibilityStatus()
		nvda = desktop.startNVDA(webSession.BROWSE_CONFIG)
		nvda.waitForLog("NVDA initialized", STARTUP_BOUND)
		start(desktop, "gridCells.html")
		deadline = time.monotonic() + STARTED_BOUND
		while not any("Alpha link" in spoken for spoken in desktop.spokenSince(0)):
			assert time.monotonic() < deadline, f"the grid was not reached: {desktop.spokenSince(0)}"
			time.sleep(0.1)
		time.sleep(SETTLE)
		heard = []
		for _ in range(4):
			mark = desktop.mark()
			desktop.press("Right")
			time.sleep(SETTLE * 2)
			heard.append(desktop.spokenSince(mark))
	same, more, selected, headed = heard
	assert same == ["Bravo link"], heard
	assert more[-1] == "Edit button" and any("Charlie" in spoken for spoken in more), heard
	assert selected[-1] == "Delta link" and any("selected" in spoken for spoken in selected), heard
	assert headed[-1] == "Echo link" and any("Winner" in spoken for spoken in headed), heard
