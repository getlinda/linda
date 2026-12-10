"""OCR with Tesseract: NVDA+r reads the navigator object from the screen, and Enter on a recognized word
clicks it. Run under the rig:

	nix develop . -c tests/linux/rig python3 -m pytest -q tests/linux/test_ocr.py
"""

import queue
import threading
from collections.abc import Iterator
from pathlib import Path

import harness
import pytest
from desktopSession import DesktopSession
from test_keys import configText

STARTUP_TIMEOUT = 60.0
#: Seconds one recognition may take on a busy machine.
OCR_TIMEOUT = 30.0
TEXT = "Download the quarterly report"


@pytest.fixture
def desktop(tmp_path: Path) -> Iterator[DesktopSession]:
	with DesktopSession(tmp_path / "desktop") as session:
		yield session


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_recognizesAndActivates(desktop: DesktopSession, tmp_path: Path, theme: str):
	config = tmp_path / "nvda.ini"
	config.write_text(configText("desktop", 6) + "[mouse]\n\tenableMouseTracking = False\n")
	app = desktop.startApp(desktop.fixture("ocrWindow", theme), title="Recognition window")
	desktop.startNVDA(config)
	desktop.expect("Recognition window", since=0, timeout=STARTUP_TIMEOUT)
	mark = desktop.mark()
	desktop.press("Insert+r")
	desktop.expect("Recognizing", "Result document", since=mark, timeout=OCR_TIMEOUT)
	mark = desktop.mark()
	desktop.press("Insert+Up")
	desktop.expect(TEXT, since=mark)
	mark = desktop.mark()
	printed: queue.Queue[str] = queue.Queue()
	threading.Thread(target=lambda: [printed.put(line.strip()) for line in app.stdout], daemon=True).start()
	assert printed.get(timeout=10) == "ready"
	desktop.press("Return")
	assert printed.get(timeout=10) == "clicked"
	desktop.press("Escape")
	desktop.expect(f"{TEXT} button", since=mark)
	desktop.nvda.process.terminate()
	desktop.nvda.waitForExit(20)
	desktop.nvda.assertClean(logNames=("nvda.log",))


def test_languagesAndTsv(tmp_path: Path):
	done = harness.runChild(
		tmp_path,
		"""
		import languageHandler

		languageHandler.setLanguage("en")
		from linuxPlatform import tesseract

		assert "eng" in tesseract.getLanguages()
		pick = tesseract._getInitialLanguage
		assert pick("pt_BR", ["eng", "por"]) == "por"
		assert pick("zh_TW", ["chi_sim", "chi_tra", "eng"]) == "chi_tra"
		assert pick("xx", ["deu", "eng"]) == "eng"
		assert pick("xx", ["deu", "fra"]) == "deu"
		import NVDAHelper  # noqa: F401
		from contentRecog import tesseractOcr

		header = "level\\tpage\\tblock\\tpar\\tline\\tword\\tleft\\ttop\\twidth\\theight\\tconf\\ttext"
		rows = [
			"4\\t1\\t1\\t1\\t1\\t0\\t0\\t0\\t90\\t10\\t-1\\t",
			"5\\t1\\t1\\t1\\t1\\t1\\t0\\t0\\t40\\t10\\t96\\tone",
			"5\\t1\\t1\\t1\\t1\\t2\\t50\\t0\\t40\\t10\\t96\\ttwo",
			"5\\t1\\t1\\t1\\t2\\t1\\t0\\t20\\t40\\t10\\t96\\tthree",
			"5\\t1\\t1\\t1\\t2\\t2\\t50\\t20\\t40\\t10\\t96\\t ",
		]
		words = tesseractOcr._parseTsv("\\n".join([header, *rows]))
		assert [[word["text"] for word in line] for line in words] == [["one", "two"], ["three"]]
		""",
	)
	assert not done.problems(), done.problems()
