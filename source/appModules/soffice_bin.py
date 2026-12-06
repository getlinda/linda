# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2006-2026 NV Access Limited, getlinda/linda contributors
# This file may be used under the terms of the GNU General Public License, version 2 or later.
# For full terms see: https://www.gnu.org/licenses/gpl-2.0.html

"""App module for LibreOffice on Linux (AT-SPI).

On Linux the LibreOffice process is soffice.bin, so this module is loaded as soffice_bin.
LibreOffice exposes its UI through AT-SPI rather than Windows' IAccessible, so the
Windows soffice.py app module (based on comtypes/IAccessible) does not apply here.

This module provides Linux-specific behaviour, starting with Writer (issue #147):
when moving line by line through a Writer document with the arrow keys, Linda speaks
"paragraph multi line editable" on every line. Only the line's text should be spoken
while moving within the document; the paragraph's role and states are announced only
when entering the paragraph from outside.
"""

import appModuleHandler
import controlTypes
from NVDAObjects.AtSpi import AtSpi


class WriterParagraph(AtSpi):
    """A paragraph inside a LibreOffice Writer text document.

    Speaking only the line's text when the caret moves within the document, and
    suppressing the paragraph role and the multi-line/editable states that would
    otherwise be repeated on every line.
    """

    def _get_states(self):
        states = super()._get_states()
        states.discard(controlTypes.State.MULTILINE)
        states.discard(controlTypes.State.EDITABLE)
        return states

    def _get_roleText(self):
        # Suppress the spoken "paragraph" role when moving within a document.
        return ""

    def _get_value(self):
        """Return the paragraph's text content as its value.

        This gives the paragraph a 'value' so that the role is not spoken on focus
        (per getPropertiesSpeech logic: role is suppressed when object has name or value).
        """
        if "Text" in self.atspiInterfaces:
            try:
                from NVDAObjects.AtSpi import _client
                text = _client().text(self.node)
                return text or None
            except Exception:
                pass
        return super().value


class AppModule(appModuleHandler.AppModule):
    """App module for LibreOffice on Linux (executable: soffice.bin)."""

    def chooseNVDAObjectOverlayClasses(self, obj, clsList):
        if obj.role == controlTypes.Role.PARAGRAPH and self._isWriterParagraph(obj):
            clsList.insert(0, WriterParagraph)

    def _isWriterParagraph(self, obj) -> bool:
        """Walk up the object tree looking for a text document ancestor.

        Paragraphs are children of a document object in Writer. We stop at
        application/window boundaries to avoid misclassifying paragraphs from
        other toolkits or contexts.
        """
        ancestor = obj.parent
        while ancestor is not None:
            if ancestor.role == controlTypes.Role.DOCUMENT:
                return True
            if ancestor.role in (
                controlTypes.Role.APPLICATION,
                controlTypes.Role.WINDOW,
                controlTypes.Role.FRAME,
            ):
                return False
            ancestor = ancestor.parent
        return False
