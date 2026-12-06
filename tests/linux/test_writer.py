"""A LibreOffice Writer document read line by line (issue #147).

Writer's document view is a document frame with a child for each paragraph.
When moving with Down arrow, Linda should speak only the line's text,
not "paragraph multi line editable" on every line.

The dev shell names LibreOffice as LINDA_LIBREOFFICE.
"""

import os
import subprocess
import time
from pathlib import Path

import webSession
from desktopSession import DesktopSession

# Paragraphs in the test document
PARAGRAPHS = (
	"First paragraph of the test document.",
	"Second paragraph with some text.",
	"Third paragraph here.",
	"Fourth and final paragraph.",
)

# Seconds from Writer's start to the document read from its top.
READ_BOUND = 30.0
SETTLE = 1.0


def write_odt(path: Path) -> None:
	"""Create a minimal ODT file with the test paragraphs."""
	import zipfile

	manifest = """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">
 <manifest:file-entry manifest:media-type="application/vnd.oasis.opendocument.text" manifest:full-path="/"/>
 <manifest:file-entry manifest:media-type="text/xml" manifest:full-path="content.xml"/>
 <manifest:file-entry manifest:media-type="text/xml" manifest:full-path="styles.xml"/>
 <manifest:file-entry manifest:media-type="text/xml" manifest:full-path="meta.xml"/>
 <manifest:file-entry manifest:media-type="text/xml" manifest:full-path="settings.xml"/>
</manifest:manifest>"""

	paragraphs_xml = "\n   ".join(f'<text:p text:style-name="Standard">{p}</text:p>' for p in PARAGRAPHS)
	content = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:fo:1.0">
 <office:automatic-styles/>
 <office:body>
  <office:text>
   {paragraphs_xml}
  </office:text>
 </office:body>
</office:document-content>"""

	styles = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-styles xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:fo:1.0">
 <office:styles>
  <style:style style:name="Standard" style:family="paragraph" style:class="text">
   <style:paragraph-properties fo:margin-top="0in" fo:margin-bottom="0in" fo:margin-left="0in" fo:margin-right="0in"/>
   <style:text-properties fo:font-size="12pt" style:font-size-asian="12pt" style:font-size-complex="12pt"/>
  </style:style>
 </office:styles>
</office:document-styles>"""

	meta = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xlink="http://www.w3.org/1999/xlink">
 <office:meta>
  <dc:title>Test Writer Document</dc:title>
  <meta:generator>Manual ODT creation for Linda testing</meta:generator>
 </office:meta>
</office:document-meta>"""

	settings = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-settings xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0">
 <office:settings/>
</office:document-settings>"""

	with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
		z.writestr("META-INF/manifest.xml", manifest)
		z.writestr("content.xml", content)
		z.writestr("styles.xml", styles)
		z.writestr("meta.xml", meta)
		z.writestr("settings.xml", settings)


def test_writerParagraphNavigation(tmp_path: Path):
	"""Test that moving through Writer paragraphs with Down speaks only line text."""
	webSession.requireBrowseLibraries()
	libreoffice = Path(os.environ["LINDA_LIBREOFFICE"])
	odt = tmp_path / "TestDocument.odt"
	write_odt(odt)

	with DesktopSession(tmp_path / "desktop") as desktop:
		# Start LibreOffice Writer with the test document
		# Disable welcome screen and set locale for CLDR
		env = dict(os.environ)
		env["LANG"] = "en_US.UTF-8"
		env["LC_ALL"] = "en_US.UTF-8"
		with open(tmp_path / "writer.log", "w") as log:
			writer = subprocess.Popen(
				[
					str(libreoffice / "bin" / "soffice"),
					"--writer",
					"--nologo",
					"--norestore",
					str(odt),
				],
				env=env,
				stdout=log,
				stderr=log,
			)
		desktop._apps.append(writer)

		# Start NVDA with browse config (for document reading)
		nvda = desktop.startNVDA(webSession.BROWSE_CONFIG)
		nvda.waitForLog("NVDA initialized", 60)

		# Wait for and dismiss the welcome dialog if it appears
		time.sleep(2)
		desktop.press("Escape")
		time.sleep(SETTLE)

		# The document opens with focus on the first paragraph.
		# It should speak only the first paragraph's text, not "paragraph multi line editable".
		desktop.expect(PARAGRAPHS[0], since=0, timeout=READ_BOUND)
		time.sleep(SETTLE)

		# Move to the top of the document (already there)
		desktop.press("Control_L")
		time.sleep(SETTLE)
		mark = desktop.mark()
		desktop.press("control+Home")
		desktop.expect(PARAGRAPHS[0], since=mark)

		# Navigate down through paragraphs with Down arrow
		# Each should speak only the line text, not "paragraph multi line editable"
		for line in PARAGRAPHS[1:]:
			mark = desktop.mark()
			desktop.press("Down")
			desktop.expect(line, since=mark)

		desktop.close()
		nvda.assertClean(logNames=("nvda.log",))


if __name__ == "__main__":
	import tempfile

	test_writerParagraphNavigation(Path(tempfile.mkdtemp()))
