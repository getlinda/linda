"""Tools -> Wine prefix setup dialog for discovering and configuring Wine/Proton prefixes."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import wx
from linuxPlatform.wine import prefixes, setup
from logHandler import log

import gui

_SOURCE_LABELS = {
	"bottles-flatpak": _("Bottles (Flatpak)"),
	"bottles": _("Bottles"),
	"steam": _("Steam / Proton"),
	"lutris": _("Lutris"),
	"heroic": _("Heroic"),
	"wine": _("Wine"),
	"registered": _("Registered"),
	"custom": _("Custom"),
}

_STATUS_LABELS = {
	"configured": _("Configured"),
	"auto_runtime": _("Automatic (runtime)"),
	"needs_update": _("Needs update"),
	"not_configured": _("Not configured"),
	"uninitialized": _("Uninitialized"),
}


class WinePrefixSetupDialog(wx.Dialog):
	"""Dialog to discover Wine/Proton/Bottles prefixes and configure Linda support."""

	def __init__(self, parent: wx.Window):
		super().__init__(
			parent,
			# Translators: Title of the Wine prefix setup dialog.
			title=_("Wine Prefix Setup"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._entries: list[prefixes.DiscoveredWinePrefix] = []
		self._customPaths: list[Path] = []
		self._busy = False

		mainSizer = wx.BoxSizer(wx.VERTICAL)

		# Translators: Introductory instructions in the Wine Prefix Setup dialog.
		intro = wx.StaticText(
			self,
			label=_(
				"Select a Wine, Bottles, Steam, Lutris, or Heroic prefix to configure Linda accessibility "
				"support and required Flatpak permissions."
			),
		)
		intro.Wrap(640)
		mainSizer.Add(intro, flag=wx.ALL | wx.EXPAND, border=10)

		self._listCtrl = wx.ListCtrl(
			self,
			style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
			size=(680, 260),
		)
		self._listCtrl.InsertColumn(0, _("Name"), width=150)
		self._listCtrl.InsertColumn(1, _("Source"), width=120)
		self._listCtrl.InsertColumn(2, _("Arch"), width=60)
		self._listCtrl.InsertColumn(3, _("Status"), width=140)
		self._listCtrl.InsertColumn(4, _("Path"), width=210)
		self._listCtrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._onSelectionChanged)
		self._listCtrl.Bind(wx.EVT_LIST_ITEM_DESELECTED, self._onSelectionChanged)
		mainSizer.Add(self._listCtrl, proportion=1, flag=wx.LEFT | wx.RIGHT | wx.EXPAND, border=10)

		self._statusText = wx.StaticText(self, label="")
		mainSizer.Add(self._statusText, flag=wx.ALL | wx.EXPAND, border=10)

		btnSizer = wx.BoxSizer(wx.HORIZONTAL)
		self._setupSelectedBtn = wx.Button(self, label=_("&Set up selected"))
		self._setupAllBtn = wx.Button(self, label=_("Set up &all"))
		self._removeBtn = wx.Button(self, label=_("&Remove setup"))
		self._browseBtn = wx.Button(self, label=_("&Browse..."))
		self._refreshBtn = wx.Button(self, label=_("Re&fresh"))
		self._closeBtn = wx.Button(self, id=wx.ID_CLOSE, label=_("&Close"))

		for btn in (
			self._setupSelectedBtn,
			self._setupAllBtn,
			self._removeBtn,
			self._browseBtn,
			self._refreshBtn,
			self._closeBtn,
		):
			btnSizer.Add(btn, flag=wx.RIGHT, border=6)

		mainSizer.Add(btnSizer, flag=wx.ALL | wx.ALIGN_RIGHT, border=10)

		self._setupSelectedBtn.Bind(wx.EVT_BUTTON, self._onSetupSelected)
		self._setupAllBtn.Bind(wx.EVT_BUTTON, self._onSetupAll)
		self._removeBtn.Bind(wx.EVT_BUTTON, self._onRemoveSelected)
		self._browseBtn.Bind(wx.EVT_BUTTON, self._onBrowse)
		self._refreshBtn.Bind(wx.EVT_BUTTON, self._onRefresh)
		self._closeBtn.Bind(wx.EVT_BUTTON, lambda evt: self.Close())
		self.Bind(wx.EVT_CLOSE, self._onClose)
		self.SetEscapeId(wx.ID_CLOSE)

		self.SetSizerAndFit(mainSizer)
		self.CentreOnParent()
		self._refreshPrefixes()
		self._listCtrl.SetFocus()

	def _formatStatus(self, entry: prefixes.DiscoveredWinePrefix) -> str:
		base = _STATUS_LABELS.get(entry.status, entry.status)
		if entry.isRunning:
			return _("{status} (Running)").format(status=base)
		return base

	def _refreshPrefixes(self, selectPath: Path | None = None) -> None:
		scanned = prefixes.scanKnownPrefixes()
		seen = {os.path.realpath(e.path) for e in scanned}
		for custom in self._customPaths:
			real = os.path.realpath(custom)
			if real in seen or not custom.is_dir():
				continue
			seen.add(real)
			arch = setup.detectPrefixArch(custom)
			scanned.append(
				prefixes.DiscoveredWinePrefix(
					path=Path(real),
					name=custom.name or real,
					source="custom",
					arch=arch,
					flatpakAppId=prefixes.detectFlatpakAppId(custom),
					wineLoader=None,
					status=prefixes.computePrefixStatus(
						Path(real),
						arch,
						flatpakAppId=prefixes.detectFlatpakAppId(custom),
						source="custom",
					),
					isRunning=prefixes.isPrefixRunning(Path(real)),
				)
			)

		self._entries = scanned
		self._listCtrl.DeleteAllItems()
		selectedIdx = 0 if self._entries else -1
		targetReal = os.path.realpath(selectPath) if selectPath is not None else None
		for idx, entry in enumerate(self._entries):
			row = self._listCtrl.InsertItem(idx, entry.name)
			self._listCtrl.SetItem(row, 1, _SOURCE_LABELS.get(entry.source, entry.source))
			self._listCtrl.SetItem(row, 2, entry.arch)
			self._listCtrl.SetItem(row, 3, self._formatStatus(entry))
			self._listCtrl.SetItem(row, 4, str(entry.path))
			if targetReal and os.path.realpath(entry.path) == targetReal:
				selectedIdx = row

		if selectedIdx >= 0:
			self._listCtrl.Select(selectedIdx)
			self._listCtrl.Focus(selectedIdx)
		self._updateButtons()

	def _selectedEntry(self) -> prefixes.DiscoveredWinePrefix | None:
		idx = self._listCtrl.GetFirstSelected()
		if idx < 0 or idx >= len(self._entries):
			return None
		return self._entries[idx]

	def _onSelectionChanged(self, evt: wx.ListEvent) -> None:
		self._updateButtons()
		evt.Skip()

	def _updateButtons(self) -> None:
		hasSel = self._selectedEntry() is not None
		hasAny = bool(self._entries)
		self._setupSelectedBtn.Enable(not self._busy and hasSel)
		self._setupAllBtn.Enable(not self._busy and hasAny)
		self._removeBtn.Enable(not self._busy and hasSel)
		self._browseBtn.Enable(not self._busy)
		self._refreshBtn.Enable(not self._busy)
		self._closeBtn.Enable(not self._busy)

	def _setBusy(self, busy: bool, message: str = "") -> None:
		self._busy = busy
		if message:
			self._statusText.SetLabel(message)
		self._updateButtons()

	def _confirmStopRunning(self, runningEntries: list[prefixes.DiscoveredWinePrefix]) -> bool:
		names = ", ".join(e.name for e in runningEntries)
		# Translators: Confirmation dialog when Wine apps are running in a prefix being configured.
		msg = _(
			"Wine applications are currently running in: {names}.\n\n"
			"Linda needs to stop the running Wine session to update the prefix safely. "
			"Press Continue to stop it and complete setup, or Cancel to abort."
		).format(names=names)
		dlg = wx.MessageDialog(
			self,
			msg,
			_("Wine Session Running"),
			style=wx.OK | wx.CANCEL | wx.ICON_WARNING,
		)
		dlg.SetOKCancelLabels(_("&Continue"), _("&Cancel"))
		try:
			return dlg.ShowModal() == wx.ID_OK
		finally:
			dlg.Destroy()

	def _runSetupTargets(self, targets: list[prefixes.DiscoveredWinePrefix]) -> None:
		if not targets:
			return
		running = [e for e in targets if prefixes.isPrefixRunning(e.path)]
		stopFirst = False
		if running:
			if not self._confirmStopRunning(running):
				return
			stopFirst = True

		self._setBusy(True, _("Configuring selected Wine prefixes..."))
		focusPath = targets[0].path

		def worker() -> None:
			errors: list[str] = []
			configuredCount = 0
			stoppedAny = False
			for entry in targets:
				try:
					if stopFirst and prefixes.isPrefixRunning(entry.path):
						if not prefixes.stopRunningPrefix(entry.path):
							raise RuntimeError(
								_("Timed out stopping running Wine session in {name}.").format(
									name=entry.name
								)
							)
						stoppedAny = True
					setup.setupPrefix(
						entry.path,
						wineLoader=entry.wineLoader,
						configureFlatpak=True,
					)
					configuredCount += 1
				except Exception as exc:  # noqa: BLE001
					log.error(f"WinePrefixSetupDialog: failed configuring {entry.path}: {exc}")
					errors.append(f"{entry.name}: {exc}")

			def done() -> None:
				if not self:
					return
				self._setBusy(False)
				self._refreshPrefixes(selectPath=focusPath)
				if errors:
					self._statusText.SetLabel(
						_("Configured {ok} prefix(es); {err} failed.").format(
							ok=configuredCount,
							err=len(errors),
						)
					)
					gui.messageBox(
						"\n".join(errors),
						_("Wine Prefix Setup Error"),
						style=wx.OK | wx.ICON_ERROR,
						parent=self,
					)
				else:
					if stoppedAny:
						msg = _(
							"Configured {count} prefix(es). Stopped Wine sessions can now be relaunched."
						).format(count=configuredCount)
					else:
						msg = _("Configured {count} prefix(es) successfully.").format(count=configuredCount)
					self._statusText.SetLabel(msg)
					gui.messageBox(
						msg,
						_("Wine Prefix Setup"),
						style=wx.OK | wx.ICON_INFORMATION,
						parent=self,
					)

			wx.CallAfter(done)

		threading.Thread(target=worker, daemon=True, name="linda-wine-prefix-setup").start()

	def _onSetupSelected(self, evt: wx.CommandEvent) -> None:
		entry = self._selectedEntry()
		if entry is not None:
			self._runSetupTargets([entry])

	def _onSetupAll(self, evt: wx.CommandEvent) -> None:
		if self._entries:
			self._runSetupTargets(list(self._entries))

	def _confirmRemoveSetup(self, entry: prefixes.DiscoveredWinePrefix) -> bool:
		# Translators: Confirmation dialog before removing Linda setup from a Wine prefix.
		msg = _(
			'Are you sure you want to remove Linda accessibility setup from "{name}"?\n\n'
			"This will unregister Linda's Wine services and remove staged Linda files from this prefix."
		).format(name=entry.name)
		dlg = wx.MessageDialog(
			self,
			msg,
			_("Confirm Remove Setup"),
			style=wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
		)
		dlg.SetYesNoLabels(_("&Yes, Delete"), _("&No, Cancel"))
		try:
			return dlg.ShowModal() == wx.ID_YES
		finally:
			dlg.Destroy()

	def _onRemoveSelected(self, evt: wx.CommandEvent) -> None:
		entry = self._selectedEntry()
		if entry is None:
			return
		if not self._confirmRemoveSetup(entry):
			return
		stopFirst = False
		if prefixes.isPrefixRunning(entry.path):
			if not self._confirmStopRunning([entry]):
				return
			stopFirst = True

		self._setBusy(True, _("Removing Linda Wine setup from {name}...").format(name=entry.name))
		targetPath = entry.path

		def worker() -> None:
			errMsg: str | None = None
			try:
				if stopFirst and prefixes.isPrefixRunning(entry.path):
					prefixes.stopRunningPrefix(entry.path)
				setup.unsetupPrefix(entry.path, wineLoader=entry.wineLoader)
			except Exception as exc:  # noqa: BLE001
				log.error(f"WinePrefixSetupDialog: failed removing setup from {entry.path}: {exc}")
				errMsg = str(exc)

			def done() -> None:
				if not self:
					return
				self._setBusy(False)
				self._refreshPrefixes(selectPath=targetPath)
				if errMsg:
					self._statusText.SetLabel(errMsg)
					gui.messageBox(errMsg, _("Error"), style=wx.OK | wx.ICON_ERROR, parent=self)
				else:
					msg = _("Removed Linda setup from {name}.").format(name=entry.name)
					self._statusText.SetLabel(msg)
					gui.messageBox(
						msg, _("Wine Prefix Setup"), style=wx.OK | wx.ICON_INFORMATION, parent=self
					)

			wx.CallAfter(done)

		threading.Thread(target=worker, daemon=True, name="linda-wine-prefix-unsetup").start()

	def _onBrowse(self, evt: wx.CommandEvent) -> None:
		dlg = wx.DirDialog(
			self,
			_("Select Wine prefix directory"),
			defaultPath=str(Path.home()),
			style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
		)
		try:
			if dlg.ShowModal() != wx.ID_OK:
				return
			chosen = Path(dlg.GetPath())
		finally:
			dlg.Destroy()
		if not ((chosen / "system.reg").is_file() or (chosen / "drive_c").is_dir()):
			gui.messageBox(
				_("The selected folder does not appear to be a Wine prefix."),
				_("Invalid Wine Prefix"),
				style=wx.OK | wx.ICON_ERROR,
				parent=self,
			)
			return
		if chosen not in self._customPaths:
			self._customPaths.append(chosen)
		self._refreshPrefixes(selectPath=chosen)

	def _onRefresh(self, evt: wx.CommandEvent) -> None:
		sel = self._selectedEntry()
		self._refreshPrefixes(selectPath=sel.path if sel else None)

	def _onClose(self, evt: wx.CloseEvent) -> None:
		if self._busy:
			evt.Veto()
			return
		self.EndModal(wx.ID_CLOSE)
