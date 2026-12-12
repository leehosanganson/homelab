"""Checks for the expiring-credential inventory and its reminder logic."""

import datetime as dt
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check", ROOT / "scripts/credential-expiry-check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def cred(name, expires):
    return {"name": name, "id": name, "expires": expires, "used_by": "x", "renew": "y"}


class InventoryTests(unittest.TestCase):
    def test_repository_inventory_is_valid(self):
        warn_days, creds = check.load(check.DEFAULT_INVENTORY)
        self.assertGreater(warn_days, 0)
        self.assertTrue(creds)

    def test_rejects_missing_fields_and_string_dates(self):
        for text in (
            '[[credential]]\nname = "a"\nexpires = 2027-01-01\n',
            '[[credential]]\nname = "a"\nid = "a"\nused_by = "x"\nrenew = "y"\nexpires = "2027-01-01"\n',
        ):
            with tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
                f.write(text)
                f.flush()
                with self.assertRaises(ValueError):
                    check.load(f.name)


class DueTests(unittest.TestCase):
    today = dt.date(2027, 1, 1)

    def test_only_credentials_inside_the_window_are_due_soonest_first(self):
        creds = [cred("late", dt.date(2027, 3, 1)), cred("soon", dt.date(2027, 1, 20)),
                 cred("edge", dt.date(2027, 1, 31)), cred("gone", dt.date(2026, 12, 30))]
        self.assertEqual([(c["name"], d) for c, d in check.due(creds, self.today, 30)],
                         [("gone", -2), ("soon", 19), ("edge", 30)])

    def test_title_is_stable_across_days_so_issues_are_not_duplicated(self):
        c = cred("x", dt.date(2027, 1, 10))
        self.assertEqual(check.title(c), check.title(dict(c, expires=dt.date(2027, 1, 11))))

    def test_dry_run_never_fails_on_expired_credentials(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
            f.write('[[credential]]\nname = "a"\nid = "a"\nused_by = "x"\nrenew = "y"\nexpires = 2020-01-01\n')
            f.flush()
            self.assertEqual(check.main([f.name, "--dry-run"]), 0)


if __name__ == "__main__":
    unittest.main()
