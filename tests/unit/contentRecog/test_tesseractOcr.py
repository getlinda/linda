# A part of Linda.
# See the project's license for copying conditions.

"""Tests for local Tesseract optical character recognition."""

import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

from contentRecog import RecogImageInfo
from contentRecog import tesseractOcr as ocr
from PIL import Image

HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def makeTsv(*words):
	rows = [HEADER]
	for number, word in enumerate(words, 1):
		line, x, y, width, height, text = word
		rows.append(
			"\t".join(
				map(
					str,
					(
						5,
						1,
						1,
						1,
						line,
						number,
						x,
						y,
						width,
						height,
						95,
						text,
					),
				)
			)
		)
	return "\n".join(rows) + "\n"


class TestTsvParser(unittest.TestCase):
	def setUp(self):
		self.info = RecogImageInfo(100, 200, 400, 300, 2)

	def test_multipleLines(self):
		result = ocr.parseTsv(
			makeTsv(
				(1, 20, 20, 40, 20, "Hello"),
				(1, 70, 20, 40, 20, "world"),
				(2, 20, 50, 40, 20, "Linda"),
			),
			self.info,
		)
		self.assertEqual(result.text, "Hello world\nLinda\n")

	def test_unicode(self):
		result = ocr.parseTsv(
			makeTsv(
				(1, 20, 20, 40, 20, "café"),
			),
			self.info,
		)
		self.assertEqual(result.text, "café\n")

	def test_emptyResult(self):
		with self.assertRaises(ocr.NoTextRecognized):
			ocr.parseTsv(makeTsv(), self.info)

	def test_invalidHeader(self):
		with self.assertRaises(RuntimeError):
			ocr.parseTsv("invalid", self.info)

	def test_invalidRecord(self):
		with self.assertRaises(RuntimeError):
			ocr.parseTsv(HEADER + "\n5\t1\n", self.info)

	def test_invalidCoordinates(self):
		for x, y, width, height in (
			(-1, 0, 20, 20),
			(0, -1, 20, 20),
			(0, 0, 0, 20),
			(0, 0, 20, 0),
			(790, 0, 20, 20),
			(0, 590, 20, 20),
		):
			with self.subTest(x=x, y=y, width=width, height=height), self.assertRaises(RuntimeError):
				ocr.parseTsv(
					makeTsv(
						(1, x, y, width, height, "invalid"),
					),
					self.info,
				)


class TestLanguageSelection(unittest.TestCase):
	def test_explicitLanguage(self):
		self.assertEqual(
			ocr.resolveLanguage("fra", "en_US", ["eng", "fra"]),
			"fra",
		)

	def test_missingExplicitLanguage(self):
		self.assertIsNone(ocr.resolveLanguage("fra", "en_US", ["eng"]))

	def test_automaticLanguage(self):
		self.assertEqual(
			ocr.resolveLanguage("", "de_DE", ["eng", "deu"]),
			"deu",
		)

	def test_englishFallback(self):
		self.assertEqual(
			ocr.resolveLanguage("", "de_DE", ["eng"]),
			"eng",
		)

	def test_traditionalChinese(self):
		self.assertEqual(
			ocr.resolveLanguage("", "zh_TW", ["chi_sim", "chi_tra"]),
			"chi_tra",
		)

	def test_noLanguages(self):
		self.assertIsNone(ocr.resolveLanguage("", "en_US", []))

	def test_discovery(self):
		completed = Mock()
		completed.stdout = "List of available languages (4):\neng\nfra\nosd\nequ\n"
		with patch.object(ocr.subprocess, "run", return_value=completed):
			self.assertEqual(ocr.getInstalledLanguages(), ["eng", "fra"])

	def test_missingExecutable(self):
		with patch.object(ocr.subprocess, "run", side_effect=FileNotFoundError):
			self.assertEqual(ocr.getInstalledLanguages(), [])


class TestResize(unittest.TestCase):
	def test_smallNavigatorObject(self):
		self.assertEqual(ocr.TesseractOcr().getResizeFactor(91, 71), 4)

	def test_mediumNavigatorObject(self):
		self.assertEqual(ocr.TesseractOcr().getResizeFactor(400, 300), 2)

	def test_largeNavigatorObject(self):
		self.assertEqual(ocr.TesseractOcr().getResizeFactor(800, 600), 1)

	def test_foregroundWindow(self):
		self.assertEqual(ocr.TesseractOcr(foreground=True).getResizeFactor(1920, 1080), 2)

	def test_largeForegroundWindow(self):
		self.assertEqual(ocr.TesseractOcr(foreground=True).getResizeFactor(3840, 2160), 1)


class TestHybridRecognition(unittest.TestCase):
	def setUp(self):
		self.info = RecogImageInfo(0, 0, 800, 600, 1)

	def test_mergeMissingMenu(self):
		primary = ocr.parseTsv(
			makeTsv(
				(1, 20, 100, 60, 20, "Document"),
			),
			self.info,
		)
		supplementary = ocr.parseTsv(
			makeTsv(
				(1, 20, 10, 30, 20, "File"),
				(1, 60, 10, 30, 20, "Edit"),
				(2, 20, 100, 60, 20, "Document"),
			),
			self.info,
		)

		result = ocr.mergeUpperRegion(primary, supplementary, self.info)

		self.assertEqual(result.text, "File Edit\nDocument\n")
		self.assertEqual(primary.text, "Document\n")


class TestRecognitionWorker(unittest.TestCase):
	def setUp(self):
		self.info = RecogImageInfo(0, 0, 400, 300, 1)
		self.image = Image.new("RGB", (400, 300))
		self.job = threading.Event()
		self.results = []

	def makeProcess(self, output, returncode=0):
		process = Mock()
		process.returncode = returncode
		process.communicate.return_value = (output.encode("utf-8"), b"")
		return process

	def runWorker(self, processes, foreground=True):
		recognizer = ocr.TesseractOcr(foreground=foreground)
		with (
			patch.object(ocr, "getInstalledLanguages", return_value=["eng"]),
			patch.object(ocr.subprocess, "Popen", side_effect=processes) as popen,
		):
			recognizer._recognizeWorker(
				self.job,
				self.image,
				self.info,
				self.results.append,
			)
		return [call.args[0][call.args[0].index("--psm") + 1] for call in popen.call_args_list]

	def test_skipUnnecessaryFallback(self):
		modes = self.runWorker(
			[
				self.makeProcess(
					makeTsv(
						(1, 10, 100, 60, 20, "Document"),
					)
				),
				self.makeProcess(
					makeTsv(
						(1, 10, 10, 30, 20, "File"),
					)
				),
			]
		)
		self.assertEqual(modes, ["3", "6"])
		self.assertEqual(len(self.results), 1)
		self.assertEqual(self.results[0].text, "File\nDocument\n")

	def test_sparseFallback(self):
		modes = self.runWorker(
			[
				self.makeProcess(makeTsv()),
				self.makeProcess(
					makeTsv(
						(1, 10, 100, 60, 20, "Document"),
					)
				),
				self.makeProcess(makeTsv()),
			]
		)
		self.assertEqual(modes, ["3", "11", "6"])
		self.assertEqual(self.results[0].text, "Document\n")

	def test_preservePrimaryOnMalformedSupplement(self):
		modes = self.runWorker(
			[
				self.makeProcess(
					makeTsv(
						(1, 10, 100, 60, 20, "Document"),
					)
				),
				self.makeProcess("malformed"),
			]
		)
		self.assertEqual(modes, ["3", "6"])
		self.assertEqual(self.results[0].text, "Document\n")

	def test_preservePrimaryOnSupplementFailure(self):
		self.runWorker(
			[
				self.makeProcess(
					makeTsv(
						(1, 10, 100, 60, 20, "Document"),
					)
				),
				self.makeProcess("", returncode=1),
			]
		)
		self.assertEqual(self.results[0].text, "Document\n")

	def test_navigatorFallback(self):
		modes = self.runWorker(
			[
				self.makeProcess(makeTsv()),
				self.makeProcess(
					makeTsv(
						(1, 10, 10, 60, 20, "Navigator"),
					)
				),
			],
			foreground=False,
		)
		self.assertEqual(modes, ["11", "6"])
		self.assertEqual(self.results[0].text, "Navigator\n")

	def test_timeout(self):
		process = self.makeProcess("")
		process.communicate.side_effect = [
			subprocess.TimeoutExpired("tesseract", 15),
			(b"", b""),
		]
		self.runWorker([process])
		process.kill.assert_called_once()
		self.assertIsInstance(self.results[0], RuntimeError)

	def test_cancelledWorker(self):
		self.job.set()
		modes = self.runWorker([])
		self.assertEqual(modes, [])
		self.assertEqual(self.results, [])

	def test_cancelRunningProcess(self):
		recognizer = ocr.TesseractOcr()
		recognizer._job = self.job
		recognizer._process = Mock()
		recognizer.cancel()
		self.assertTrue(self.job.is_set())
		recognizer._process.kill.assert_called_once()
