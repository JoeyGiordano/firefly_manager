import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import settings
from core import settings_store
from storage.repository import Repository


class SettingsStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = Repository(self.tmp / "settings.db")

    def tearDown(self):
        settings_store.reset_all(self.repo)

    def test_set_override_applies_to_module_and_persists(self):
        settings_store.set_override(self.repo, "UI_APP_NAME", "Ledger Test")
        self.assertEqual(settings.UI_APP_NAME, "Ledger Test")
        self.assertEqual(json.loads(self.repo.get_setting_overrides()["UI_APP_NAME"]), "Ledger Test")

    def test_coercion_by_default_shape(self):
        settings_store.set_override(self.repo, "UI_REMEMBER_PANE_WIDTH", "false")
        self.assertIs(settings.UI_REMEMBER_PANE_WIDTH, False)
        settings_store.set_override(self.repo, "LOOPBACK_HOSTS", ["127.0.0.1", "example.test"])
        self.assertEqual(settings.LOOPBACK_HOSTS, ("127.0.0.1", "example.test"))
        settings_store.set_override(self.repo, "TRACKING_START_DATE", "2027-01-02")
        self.assertEqual(settings.TRACKING_START_DATE, date(2027, 1, 2))
        settings_store.set_override(self.repo, "UI_THEME", '{"bg": "#000"}')
        self.assertEqual(settings.UI_THEME, {"bg": "#000"})

    def test_invalid_values_are_rejected(self):
        with self.assertRaises(ValueError):
            settings_store.set_override(self.repo, "PORT", "not-a-number")
        with self.assertRaises(ValueError):
            settings_store.set_override(self.repo, "TRACKING_START_DATE", "01/02/2027")
        with self.assertRaises(KeyError):
            settings_store.set_override(self.repo, "NOT_A_SETTING", 1)

    def test_apply_all_reads_saved_overrides(self):
        self.repo.set_setting_override("UI_APP_NAME", json.dumps("From DB"))
        settings.UI_APP_NAME = "Before"
        settings_store.apply_all(self.repo)
        self.assertEqual(settings.UI_APP_NAME, "From DB")

    def test_reset_override_and_reset_all(self):
        settings_store.set_override(self.repo, "UI_APP_NAME", "Changed")
        settings_store.reset_override(self.repo, "UI_APP_NAME")
        self.assertEqual(settings.UI_APP_NAME, settings_store.DEFAULTS["UI_APP_NAME"])
        self.assertNotIn("UI_APP_NAME", self.repo.get_setting_overrides())
        settings_store.set_override(self.repo, "PORT", 6000)
        self.assertEqual(settings_store.reset_all(self.repo), 1)
        self.assertEqual(settings.PORT, settings_store.DEFAULTS["PORT"])

    def test_all_items_cover_every_uppercase_setting(self):
        names = {i["name"] for i in settings_store.all_items(self.repo)}
        self.assertEqual(names, set(settings_store.DEFAULTS))
        self.assertTrue(all(i["section"] and i["kind"] for i in settings_store.all_items(self.repo)))


if __name__ == "__main__":
    unittest.main()
