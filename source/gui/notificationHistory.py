# A part of Linda.
"""Accessible desktop notification history dialog."""

import wx
import api
import gui
import notificationHistory


class NotificationHistoryDialog(wx.Dialog):

	def __init__(self, parent):
		super().__init__(
			parent,
			title=_("Notification History"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)

		mainSizer = wx.BoxSizer(wx.VERTICAL)

		label = wx.StaticText(self, label=_("&Notifications:"))
		mainSizer.Add(label, 0, wx.ALL, 8)

		self.notificationList = wx.ListCtrl(
			self,
			style=wx.LC_REPORT | wx.LC_SINGLE_SEL,
		)
		self.notificationList.AppendColumn(_("Notification"), width=450)
		self.notificationList.AppendColumn(_("Age"), width=130)
		mainSizer.Add(
			self.notificationList,
			1,
			wx.EXPAND | wx.ALL,
			8,
		)

		buttonSizer = wx.BoxSizer(wx.HORIZONTAL)

		activateButton = wx.Button(self, label=_("&Activate"))
		copyButton = wx.Button(self, label=_("&Copy"))
		clearButton = wx.Button(self, label=_("C&lear History"))
		closeButton = wx.Button(self, wx.ID_CANCEL, _("Close"))

		for button in (
			activateButton,
			copyButton,
			clearButton,
			closeButton,
		):
			buttonSizer.Add(button, 0, wx.ALL, 5)

		mainSizer.Add(buttonSizer, 0, wx.ALIGN_RIGHT | wx.ALL, 5)

		activateButton.Bind(wx.EVT_BUTTON, self.onActivate)
		copyButton.Bind(wx.EVT_BUTTON, self.onCopy)
		clearButton.Bind(wx.EVT_BUTTON, self.onClear)
		self.notificationList.Bind(
			wx.EVT_LIST_ITEM_ACTIVATED,
			self.onActivate,
		)

		self.SetSizer(mainSizer)
		self.SetSize((700, 450))
		self.SetMinSize((450, 300))
		self.CentreOnScreen()
		self.refresh()

	def refresh(self):
		self.entries = notificationHistory.getNotifications()
		self.notificationList.DeleteAllItems()

		for entry in self.entries:
			self.notificationList.Append(
				(entry.text, notificationHistory.formatAge(entry)),
			)

		if self.entries:
			self.notificationList.Select(0)
			self.notificationList.Focus(0)

		self.notificationList.SetFocus()

	def getSelected(self):
		if notificationHistory.isLocked():
			return None
		index = self.notificationList.GetFirstSelected()
		if 0 <= index < len(self.entries):
			return self.entries[index]
		return None

	def onActivate(self, event):
		entry = self.getSelected()
		if entry is None:
			return

		actions = notificationHistory.getActions(entry)

		if not actions:
			wx.MessageBox(
				_("This notification has no available actions. "
				  "It may have expired."),
				_("Notification History"),
				wx.OK | wx.ICON_INFORMATION,
				self,
			)
			return

		index = 0

		if len(actions) > 1:
			chooser = wx.SingleChoiceDialog(
				self,
				_("Choose a notification action."),
				_("Notification Actions"),
				[action[2] for action in actions],
			)
			try:
				if chooser.ShowModal() != wx.ID_OK:
					return
				index = chooser.GetSelection()
			finally:
				chooser.Destroy()

		if notificationHistory.activateAction(actions[index]):
			self.EndModal(wx.ID_OK)
		else:
			wx.MessageBox(
				_("The notification action is no longer available."),
				_("Notification History"),
				wx.OK | wx.ICON_INFORMATION,
				self,
			)

	def onCopy(self, event):
		entry = self.getSelected()
		if entry is not None:
			api.copyToClip(entry.text, notify=True)

	def onClear(self, event):
		if wx.MessageBox(
			_("Clear all notification history?"),
			_("Notification History"),
			wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
			self,
		) == wx.YES:
			notificationHistory.clear()
			self.EndModal(wx.ID_OK)
			import ui
			wx.CallAfter(ui.message, _("No notifications"))


_dialogOpen = False


def show():
	global _dialogOpen

	if _dialogOpen:
		return

	if not notificationHistory.getNotifications():
		import ui
		ui.message(_("No notifications"))
		return

	_dialogOpen = True
	dialog = None

	try:
		dialog = NotificationHistoryDialog(gui.mainFrame)
		dialog.ShowModal()
	finally:
		if dialog is not None:
			dialog.Destroy()
		_dialogOpen = False
