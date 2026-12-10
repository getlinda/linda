# A part of NonVisual Desktop Access (NVDA)
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""The tesseract program and its languages, which contentRecog.tesseractOcr recognizes with.

The program and its language data are the system's, as Windows OCR's are Windows': installing a
distribution's language package adds the language. LINDA_TESSERACT names another program to run.

The settings dialog imports this as NVDA starts, so nothing here may import NVDA's objects.
"""

import functools
import os
import shutil
import subprocess

import config
import languageHandler
from logHandler import log

PROGRAM_VARIABLE = "LINDA_TESSERACT"
#: Seconds one recognition may take.
TIMEOUT = 60
#: Data files tesseract lists as languages that recognize no language.
_NOT_LANGUAGES = frozenset({"osd", "equ", "snum"})
#: Tesseract's name for a language: NVDA's.
_NVDA_LANGUAGES = {
	"afr": "af",
	"amh": "am",
	"ara": "ar",
	"asm": "as",
	"aze": "az",
	"bel": "be",
	"ben": "bn",
	"bod": "bo",
	"bos": "bs",
	"bre": "br",
	"bul": "bg",
	"cat": "ca",
	"ces": "cs",
	"chi_sim": "zh_CN",
	"chi_tra": "zh_TW",
	"cym": "cy",
	"dan": "da",
	"deu": "de",
	"ell": "el",
	"eng": "en",
	"epo": "eo",
	"est": "et",
	"eus": "eu",
	"fas": "fa",
	"fin": "fi",
	"fra": "fr",
	"gle": "ga",
	"glg": "gl",
	"guj": "gu",
	"heb": "he",
	"hin": "hi",
	"hrv": "hr",
	"hun": "hu",
	"hye": "hy",
	"ind": "id",
	"isl": "is",
	"ita": "it",
	"jpn": "ja",
	"kan": "kn",
	"kat": "ka",
	"kaz": "kk",
	"khm": "km",
	"kir": "ky",
	"kor": "ko",
	"lao": "lo",
	"lat": "la",
	"lav": "lv",
	"lit": "lt",
	"mal": "ml",
	"mar": "mr",
	"mkd": "mk",
	"mlt": "mt",
	"mon": "mn",
	"msa": "ms",
	"mya": "my",
	"nep": "ne",
	"nld": "nl",
	"nor": "nb_NO",
	"pan": "pa",
	"pol": "pl",
	"por": "pt",
	"ron": "ro",
	"rus": "ru",
	"sin": "si",
	"slk": "sk",
	"slv": "sl",
	"spa": "es",
	"sqi": "sq",
	"srp": "sr",
	"swa": "sw",
	"swe": "sv",
	"tam": "ta",
	"tel": "te",
	"tha": "th",
	"tur": "tr",
	"ukr": "uk",
	"urd": "ur",
	"uzb": "uz",
	"vie": "vi",
	"yid": "yi",
}


def findProgram() -> str | None:
	"""The tesseract program, or None when there is none."""
	return os.environ.get(PROGRAM_VARIABLE) or shutil.which("tesseract")


def getLanguages() -> list[str]:
	"""The languages tesseract has data for, as its -l option takes them; none without tesseract."""
	program = findProgram()
	if program is None:
		return []
	try:
		done = subprocess.run(
			[program, "--list-langs"],
			capture_output=True,
			encoding="utf-8",
			errors="replace",
			timeout=TIMEOUT,
			check=True,
		)
	except (OSError, subprocess.SubprocessError):
		log.error("Listing tesseract's languages failed", exc_info=True)  # noqa: G201
		return []
	# The first line says where the data is.
	return sorted(
		lang
		for lang in done.stdout.splitlines()[1:]
		if lang and lang not in _NOT_LANGUAGES and "/" not in lang
	)


def getLanguageDescription(lang: str) -> str:
	nvdaLang = _NVDA_LANGUAGES.get(lang)
	return (nvdaLang and languageHandler.getLanguageDescription(nvdaLang)) or lang


def _getInitialLanguage(nvdaLang: str, ocrLangs: list[str]) -> str:
	"""NVDA's language if there is data for it, else English, else the first there is."""
	primary = nvdaLang.split("_", 1)[0]
	for wanted in (
		lambda lang: _NVDA_LANGUAGES.get(lang) == nvdaLang,
		lambda lang: _NVDA_LANGUAGES.get(lang, "").split("_", 1)[0] == primary,
		lambda lang: lang == "eng",
		lambda lang: True,
	):
		for lang in ocrLangs:
			if wanted(lang):
				return lang
	raise LookupError("No tesseract languages installed")


def getConfigLanguage() -> str:
	"""The user's language for recognition, chosen and saved at the first use.

	:raises LookupError: If there are no languages.
	"""
	lang = config.conf["tesseractOcr"]["language"]
	if lang and lang in getLanguages():
		return lang
	lang = _getInitialLanguage(languageHandler.getLanguage(), getLanguages())
	config.conf["tesseractOcr"]["language"] = lang
	return lang


@functools.cache
def isAvailable() -> bool:
	"""Whether tesseract is installed, asked once, for the settings dialog's list of categories."""
	return findProgram() is not None
