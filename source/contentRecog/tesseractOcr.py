# A part of Linda.
# See the project's license for copying conditions.

"""Local optical character recognition using Tesseract."""

import io
import os
import subprocess
import threading
import time

from . import ContentRecognizer, LinesWordsResult


class NoTextRecognized(RuntimeError):
	pass


def parseTsv(output, imageInfo):
	"""Convert Tesseract word records into recognition lines."""
	lines = []
	currentLine = None

	rows = output.splitlines()
	expectedHeader = [
		"level",
		"page_num",
		"block_num",
		"par_num",
		"line_num",
		"word_num",
		"left",
		"top",
		"width",
		"height",
		"conf",
		"text",
	]

	if not rows:
		raise RuntimeError("Empty OCR output")

	if rows[0].split(chr(9)) != expectedHeader:
		raise RuntimeError("Unexpected TSV header")

	for row in rows[1:]:
		fields = row.split(chr(9), 11)
		if len(fields) != 12:
			raise RuntimeError("Invalid OCR record")

		if fields[0] != "5":
			continue

		text = fields[11].strip()
		if not text:
			continue

		lineId = tuple(fields[1:5])
		x, y, width, height = map(int, fields[6:10])

		if (
			x < 0
			or y < 0
			or width <= 0
			or height <= 0
			or x + width > imageInfo.recogWidth
			or y + height > imageInfo.recogHeight
		):
			raise RuntimeError("Invalid OCR coordinates")

		if lineId != currentLine:
			lines.append([])
			currentLine = lineId

		lines[-1].append(
			{
				"x": x,
				"y": y,
				"width": width,
				"height": height,
				"text": text,
			}
		)

	if not lines:
		raise NoTextRecognized("No text recognized")

	return LinesWordsResult(lines, imageInfo)


def _wordsOverlap(first, second):
	"""Determine whether two recognized words occupy the same area."""
	width = min(
		first["x"] + first["width"],
		second["x"] + second["width"],
	) - max(first["x"], second["x"])

	height = min(
		first["y"] + first["height"],
		second["y"] + second["height"],
	) - max(first["y"], second["y"])

	if width <= 0 or height <= 0:
		return False

	smallerArea = min(
		first["width"] * first["height"],
		second["width"] * second["height"],
	)

	return width * height >= smallerArea * 0.5


def mergeUpperRegion(primary, supplementary, imageInfo):
	"""Add missing upper-region text while preserving primary reading order."""
	lines = [list(line) for line in primary.data]
	existingWords = [word for line in lines for word in line]

	for line in supplementary.data:
		missing = [
			word for word in line if not any(_wordsOverlap(word, existing) for existing in existingWords)
		]

		if not missing:
			continue

		top = min(word["y"] for word in missing)

		index = next(
			(i for i, existingLine in enumerate(lines) if min(word["y"] for word in existingLine) > top),
			len(lines),
		)

		lines.insert(index, missing)
		existingWords.extend(missing)

	return LinesWordsResult(lines, imageInfo)


def getInstalledLanguages():
	"""Return installed Tesseract recognition language identifiers."""
	environment = os.environ.copy()
	environment["LC_ALL"] = "C"

	try:
		completed = subprocess.run(
			["tesseract", "--list-langs"],
			capture_output=True,
			encoding="utf-8",
			errors="replace",
			timeout=2,
			env=environment,
			check=True,
		)
	except (OSError, subprocess.SubprocessError):
		return []

	import re

	return sorted(
		{
			line.strip()
			for line in completed.stdout.splitlines()
			if re.fullmatch(r"[A-Za-z0-9_/-]+", line.strip()) and line.strip() not in ("osd", "equ")
		}
	)


def resolveLanguage(configured, interfaceLanguage, installed):
	"""Resolve an explicit or automatic recognition language."""
	if configured:
		return configured if configured in installed else None

	if not installed:
		return None

	locale = interfaceLanguage.lower().replace("-", "_")
	language = locale.split("_")[0]

	languageMap = {
		"ar": "ara",
		"bg": "bul",
		"ca": "cat",
		"cs": "ces",
		"da": "dan",
		"de": "deu",
		"el": "ell",
		"en": "eng",
		"es": "spa",
		"fa": "fas",
		"fi": "fin",
		"fr": "fra",
		"he": "heb",
		"hi": "hin",
		"hr": "hrv",
		"hu": "hun",
		"id": "ind",
		"it": "ita",
		"ja": "jpn",
		"ko": "kor",
		"nl": "nld",
		"no": "nor",
		"nb": "nor",
		"pl": "pol",
		"pt": "por",
		"ro": "ron",
		"ru": "rus",
		"sk": "slk",
		"sl": "slv",
		"sr": "srp",
		"sv": "swe",
		"ta": "tam",
		"th": "tha",
		"tr": "tur",
		"uk": "ukr",
		"ur": "urd",
		"vi": "vie",
		"zh": "chi_sim",
	}

	preferred = languageMap.get(language, language)

	if language == "zh" and any(part in locale.split("_") for part in ("tw", "hk", "mo", "hant")):
		preferred = "chi_tra"

	for candidate in (preferred, "eng"):
		if candidate in installed:
			return candidate

	return min(installed)


class TesseractOcr(ContentRecognizer):
	"""Recognize images asynchronously with a local OCR process."""

	def __init__(self, language="eng", foreground=False, interfaceLanguage="en"):
		super().__init__()
		self.language = language
		self.interfaceLanguage = interfaceLanguage
		self.foreground = foreground
		self._lock = threading.Lock()
		self._job = None
		self._process = None

	def getResizeFactor(self, width, height):
		if self.foreground:
			for factor in (2, 1.5):
				if int(width * factor) * int(height * factor) <= 16000000:
					return factor
			return 1
		else:
			if max(width, height) <= 200:
				return 4
			if max(width, height) <= 500:
				return 2
		return 1

	def recognize(self, pixels, imageInfo, onResult):
		self.cancel()
		job = threading.Event()

		with self._lock:
			self._job = job

		threading.Thread(
			target=self._recognizeWorker,
			args=(job, pixels, imageInfo, onResult),
			name="TesseractOCR",
			daemon=True,
		).start()

	def cancel(self):
		with self._lock:
			if self._job is not None:
				self._job.set()

			if self._process is not None:
				try:
					self._process.kill()
				except ProcessLookupError:
					pass

	def _recognizeWorker(self, job, pixels, imageInfo, onResult):
		process = None
		primaryResult = None
		deadline = time.monotonic() + 15

		try:
			from PIL import Image

			if job.is_set():
				return

			installed = getInstalledLanguages()

			if job.is_set():
				return

			if not installed:
				raise RuntimeError("No Tesseract recognition languages are available")

			language = resolveLanguage(
				self.language,
				self.interfaceLanguage,
				installed,
			)

			if language is None:
				raise RuntimeError("The selected OCR language is not installed")

			width = imageInfo.recogWidth
			height = imageInfo.recogHeight

			if width <= 0 or height <= 0:
				raise RuntimeError("Invalid image dimensions")

			if width * height > 16000000:
				raise RuntimeError("OCR image is too large")

			if isinstance(pixels, Image.Image):
				if pixels.size != (width, height):
					raise RuntimeError("Incorrect OCR image size")
				image = pixels.convert("RGB")
			else:
				raw = bytearray()

				for row in pixels:
					if job.is_set():
						return

					for pixel in row:
						raw.extend(
							(
								pixel.rgbRed,
								pixel.rgbGreen,
								pixel.rgbBlue,
							)
						)

				image = Image.frombytes("RGB", (width, height), bytes(raw))

			from PIL import ImageOps

			environment = os.environ.copy()
			environment["OMP_THREAD_LIMIT"] = "1"
			environment["LC_ALL"] = "C"

			attempts = [(image, "3" if self.foreground else "11")]

			if not self.foreground:
				attempts.append((image, "6"))

				if (
					max(
						imageInfo.screenWidth,
						imageInfo.screenHeight,
					)
					<= 200
				):
					gray = ImageOps.autocontrast(ImageOps.grayscale(image))
					attempts.extend(
						[
							(ImageOps.invert(gray), "7"),
							(image, "7"),
						]
					)
			else:
				attempts.append((image, "11"))

			result = NoTextRecognized("No text recognized")
			primaryResult = None

			upperHeight = min(
				height,
				int(180 * imageInfo.resizeFactor),
			)

			if self.foreground and upperHeight < height:
				upperImage = image.crop((0, 0, width, upperHeight))
				attempts.append((upperImage, "6"))

			for candidate, mode in attempts:
				if primaryResult is not None and candidate is image:
					continue
				if job.is_set():
					return

				buffer = io.BytesIO()
				candidate.save(buffer, format="PNG")

				if time.monotonic() >= deadline:
					if primaryResult is not None:
						break
					raise RuntimeError("OCR timed out")

				with self._lock:
					if job.is_set():
						return

					process = subprocess.Popen(
						[
							"tesseract",
							"stdin",
							"stdout",
							"-l",
							language,
							"--psm",
							mode,
							"tsv",
						],
						stdin=subprocess.PIPE,
						stdout=subprocess.PIPE,
						stderr=subprocess.PIPE,
						env=environment,
					)
					self._process = process

				try:
					output, diagnostics = process.communicate(
						input=buffer.getvalue(),
						timeout=max(0.001, deadline - time.monotonic()),
					)
				except subprocess.TimeoutExpired:
					process.kill()
					process.communicate()
					if primaryResult is not None:
						break
					raise RuntimeError("OCR timed out") from None

				if job.is_set():
					return

				if process.returncode:
					if primaryResult is not None:
						break
					raise RuntimeError("Tesseract recognition failed")

				if b"Failed loading language" in diagnostics or b"Error opening data file" in diagnostics:
					raise RuntimeError("OCR language unavailable")

				try:
					recognized = parseTsv(output.decode("utf-8"), imageInfo)
				except NoTextRecognized:
					continue

				if not self.foreground:
					result = recognized
					break

				if candidate.height < height:
					if primaryResult is not None:
						result = mergeUpperRegion(primaryResult, recognized, imageInfo)
					else:
						result = recognized
					break

				primaryResult = recognized
				result = recognized

				if upperHeight >= height:
					break

		except FileNotFoundError:
			result = (
				primaryResult if primaryResult is not None else RuntimeError("Tesseract is not installed")
			)
		except RuntimeError as error:
			result = primaryResult if primaryResult is not None else error
		except Exception:  # noqa: BLE001
			result = primaryResult if primaryResult is not None else RuntimeError("OCR recognition failed")
		finally:
			with self._lock:
				if self._process is process:
					self._process = None

		if not job.is_set():
			onResult(result)
