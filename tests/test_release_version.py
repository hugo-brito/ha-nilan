"""Calendar versions must upgrade existing Marketplace installations."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

from awesomeversion import AwesomeVersion

from tools.bump_version import bump_manifest


class ReleaseVersionTests(unittest.TestCase):
    def setUp(self):
        self.manifest = Path(self.enterContext(tempfile.TemporaryDirectory())) / "manifest.json"
        self.day = date(2026, 12, 16)

    def write_manifest(self, version):
        text = f'{{\n  "version": "{version}",\n  "dependencies": ["modbus"]\n}}\n'.encode()
        self.manifest.write_bytes(text)
        return text

    def test_first_calendar_build_upgrades_the_published_version(self):
        original = self.write_manifest("0.1.0")
        version = bump_manifest(self.manifest, self.day, ["0.1.0", "v0.1.26349.3"])
        self.assertEqual(version, "0.1.26350.1")
        self.assertEqual(self.manifest.read_bytes(), original.replace(b"0.1.0", version.encode()))
        self.assertGreater(AwesomeVersion(f"v{version}"), AwesomeVersion("0.1.0"))

    def test_revision_uses_highest_matching_tag_not_the_number_of_tags(self):
        self.write_manifest("1.2.0")
        tags = ["v1.2.26350.2", "v1.2.26350.10", "v1.2.26350.11b1", "v1.1.26350.99"]
        self.assertEqual(bump_manifest(self.manifest, self.day, tags), "1.2.26350.11")

    def test_deleted_latest_tag_cannot_cause_version_reuse(self):
        self.write_manifest("0.1.26350.4")
        self.assertEqual(bump_manifest(self.manifest, self.day, ["v0.1.26350.2"]), "0.1.26350.5")
        self.assertEqual(bump_manifest(self.manifest, date(2026, 12, 17), []), "0.1.26351.1")

    def test_prerelease_is_not_promoted_automatically(self):
        original = self.write_manifest("0.2.0b1")
        with self.assertRaisesRegex(ValueError, "stable numeric manifest version"):
            bump_manifest(self.manifest, self.day, [])
        self.assertEqual(self.manifest.read_bytes(), original)
