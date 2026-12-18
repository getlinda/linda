# A part of Linda.
# See the project's license for copying conditions.

"""Regression tests for Wayland OCR capture and activation."""

import tempfile
import unittest
from pathlib import Path

from linuxPlatform import (
	kwinScreenshot,
	portalActivation,
	portalAuthorization,
	portalScreenCast,
)
from PIL import Image


class TestDesktopMapping(unittest.TestCase):
	def setUp(self):
		self.mapping = (
			(0, (0, 0, 1920, 1080), (1536, 864)),
			(1, (1920, 0, 4320, 1350), (1920, 1080)),
		)

	def test_fractionalScale(self):
		self.assertEqual(
			portalScreenCast.mapDesktopPoint(self.mapping, 960, 540),
			(0, 768, 432),
		)

	def test_secondaryMonitor(self):
		self.assertEqual(
			portalScreenCast.mapDesktopPoint(self.mapping, 3120, 675),
			(1, 960, 540),
		)

	def test_outsideDesktop(self):
		with self.assertRaises(LookupError):
			portalScreenCast.mapDesktopPoint(self.mapping, -1, 0)

	def test_monitorGap(self):
		with self.assertRaises(LookupError):
			portalScreenCast.mapDesktopPoint(self.mapping, 100, 1200)

	def test_ambiguousMonitor(self):
		with self.assertRaises(LookupError):
			portalScreenCast.mapDesktopPoint(self.mapping + self.mapping[:1], 100, 100)


class TestActivationValidation(unittest.TestCase):
	def setUp(self):
		self.original = Image.new("RGB", (200, 100), "white")
		self.current = self.original.copy()
		self.addCleanup(self.original.close)
		self.addCleanup(self.current.close)
		self.mapping = ((0, (0, 0, 200, 100), (160, 80)),)
		self.bounds = (20, 20, 40, 40)

	def test_unchangedTarget(self):
		self.assertEqual(
			portalActivation.validateTarget(self.original, self.current, self.bounds, self.mapping),
			(0, 24, 24),
		)

	def test_changedTarget(self):
		self.current.putpixel((30, 30), (0, 0, 0))
		with self.assertRaises(LookupError):
			portalActivation.validateTarget(self.original, self.current, self.bounds, self.mapping)

	def test_changedSurroundings(self):
		self.current.putpixel((15, 15), (0, 0, 0))
		with self.assertRaises(LookupError):
			portalActivation.validateTarget(self.original, self.current, self.bounds, self.mapping)

	def test_unrelatedChange(self):
		self.current.putpixel((190, 90), (0, 0, 0))
		self.assertEqual(
			portalActivation.validateTarget(self.original, self.current, self.bounds, self.mapping),
			(0, 24, 24),
		)


class TestNavigatorCrop(unittest.TestCase):
	def setUp(self):
		self.image = Image.new("RGB", (1920, 1000))
		self.addCleanup(self.image.close)
		self.metadata = {"scale": 1.25}
		self.window = (0, 0, 1536, 800)

	def test_fractionalScale(self):
		with kwinScreenshot.cropObject(self.image, self.metadata, self.window, (0, 0, 1536, 24)) as region:
			self.assertEqual(region.size, (1920, 30))

	def test_objectOutsideWindow(self):
		with self.assertRaises(ValueError):
			kwinScreenshot.cropObject(self.image, self.metadata, self.window, (-10, 0, 100, 24))


class TestAuthorization(unittest.TestCase):
	def test_tokenLifecycle(self):
		with tempfile.TemporaryDirectory() as directory:
			self.assertIsNone(portalAuthorization.loadToken(directory, "screenCast"))
			portalAuthorization.saveToken(directory, "screenCast", "test-token")
			self.assertEqual(
				portalAuthorization.loadToken(directory, "screenCast"),
				"test-token",
			)
			self.assertIsNone(portalAuthorization.loadToken(directory, "remoteDesktop"))
			portalAuthorization.clearToken(directory, "screenCast")
			self.assertIsNone(portalAuthorization.loadToken(directory, "screenCast"))

	def test_privateTokenPermissions(self):
		with tempfile.TemporaryDirectory() as directory:
			portalAuthorization.saveToken(directory, "screenCast", "test-token")
			path = Path(directory) / "portalAuthorization" / "screenCast"
			self.assertEqual(path.stat().st_mode & 0o077, 0)
			path.chmod(0o644)
			with self.assertRaises(RuntimeError):
				portalAuthorization.loadToken(directory, "screenCast")
