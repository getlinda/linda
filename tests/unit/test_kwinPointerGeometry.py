"""Tests for optional KWin cross-window geometry translation."""

import unittest
from copy import deepcopy

from linuxPlatform import kwinPointerGeometry as geometry
from linuxPlatform.waylandPointer import PointerSample


class TestGeometry(unittest.TestCase):
	def setUp(self):
		self.sample = PointerSample(1234, 740, 379)
		self.target = geometry.WindowTarget(5678, "Target", 800, 600, 100, 80)
		self.data = {
			"cursor": [740, 407],
			"windows": [
				{
					"pid": 1234,
					"caption": "Terminal",
					"id": "source",
					"active": False,
					"hidden": False,
					"minimized": False,
					"desktop": False,
					"buffer": [0, 28, 1920, 1006],
					"client": [0, 28, 1920, 1006],
				},
				{
					"pid": 5678,
					"caption": "Target",
					"id": "target",
					"active": True,
					"hidden": False,
					"minimized": False,
					"desktop": False,
					"buffer": [2000, 28, 800, 600],
					"client": [2000, 28, 800, 600],
				},
			],
		}

	def testCrossWindowMotion(self):
		self.assertEqual(
			geometry.planMove(self.sample, self.target, self.data),
			(PointerSample(5678, 100, 80), 1360, -299),
		)

	def testStalePointer(self):
		self.data["cursor"] = [100, 100]
		self.assertIsNone(
			geometry.planMove(self.sample, self.target, self.data),
		)

	def testAmbiguousSource(self):
		self.data["windows"].append(deepcopy(self.data["windows"][0]))
		self.assertIsNone(
			geometry.planMove(self.sample, self.target, self.data),
		)

	def testUnsafeTargets(self):
		for key, value in (
			("active", False),
			("hidden", True),
			("minimized", True),
			("desktop", True),
			("caption", "Wrong window"),
			("pid", 9999),
			("buffer", [2000, 28, 900, 600]),
			("client", [2000, 30, 800, 600]),
		):
			with self.subTest(key=key):
				data = deepcopy(self.data)
				data["windows"][1][key] = value
				self.assertIsNone(
					geometry.planMove(self.sample, self.target, data),
				)

	def testInvalidCoordinates(self):
		target = geometry.WindowTarget(
			5678,
			"Target",
			800,
			600,
			float("nan"),
			80,
		)
		self.assertIsNone(
			geometry.planMove(self.sample, target, self.data),
		)
