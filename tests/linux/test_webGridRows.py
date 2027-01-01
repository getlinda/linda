"""Moving the focus through an ARIA grid, as Steam's Big Picture library is one: a row of it is entered
without being said, as its name is all its cells, and each cell reached is said alone.

LINDA_RIG_WM=marco nix develop . -c tests/linux/rig python3 -m pytest -q tests/linux/test_webGridRows.py
"""

import time
from pathlib import Path

import chromiumSession
import pytest
import webSession
from desktopSession import DesktopSession
from webSteps import SETTLE, STARTUP_BOUND

#: Seconds from the browser's window to the grid's first game being said.
STARTED_BOUND = 15.0
PAGE = "libraryGrid.html"
GAMES = ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot")
#: Each key, and the game it moves to.
MOVES = (("Down", "Delta"), ("Right", "Echo"), ("Up", "Bravo"), ("Down", "Echo"), ("Left", "Delta"))


@pytest.mark.parametrize("browser", ["chromium", "firefox"])
def test_rowOfAGridIsNotSaidAsItIsEntered(tmp_path: Path, browser: str) -> None:
	webSession.requireBrowseLibraries()
	start = chromiumSession.startChromium if browser == "chromium" else webSession.startFirefox
	with DesktopSession(tmp_path / "desktop") as desktop:
		if browser == "chromium":
			chromiumSession.clearAccessibilityStatus()
		nvda = desktop.startNVDA(webSession.BROWSE_CONFIG)
		nvda.waitForLog("NVDA initialized", STARTUP_BOUND)
		start(desktop, PAGE)
		deadline = time.monotonic() + STARTED_BOUND
		while not any("Alpha" in spoken for spoken in desktop.spokenSince(0)):
			assert time.monotonic() < deadline, f"the grid was not reached: {desktop.spokenSince(0)}"
			time.sleep(0.1)
		time.sleep(SETTLE)
		heard = {}
		for number, (key, _game) in enumerate(MOVES):
			mark = desktop.mark()
			desktop.press(key)
			time.sleep(SETTLE * 2)
			heard[number] = desktop.spokenSince(mark)
	for number, (_key, game) in enumerate(MOVES):
		named = [name for name in GAMES if any(name in spoken for spoken in heard[number])]
		assert named == [game], f"move {number}, to {game}: {heard}"
