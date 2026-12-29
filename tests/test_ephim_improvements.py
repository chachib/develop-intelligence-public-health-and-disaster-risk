import hashlib
import secrets
import sqlite3
import tempfile
import unittest
from pathlib import Path

import phi_dhis2_sync
import phi_password_reset


class Dhis2ImportTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.db"
        self.original_db_path = phi_dhis2_sync.DB_PATH
        phi_dhis2_sync.DB_PATH = str(self.db_path)

    def tearDown(self):
        phi_dhis2_sync.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def record(self, value, **updates):
        record = {
            "org_unit_uid": "ou-1",
            "facility_name": "Sample Clinic",
            "region": "Oromia",
            "hazard": "Cholera",
            "metric_type": "cases",
            "period": "2026W01",
            "value": value,
        }
        record.update(updates)
        return record

    def create_manual_signal(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE signal_clusters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT,
                    hazard_category TEXT,
                    location TEXT,
                    first_seen TEXT,
                    last_seen TEXT,
                    uncertainty_note TEXT,
                    status TEXT,
                    title TEXT,
                    ai_summary TEXT,
                    report_count INTEGER,
                    evidence_confidence TEXT,
                    onset_date TEXT,
                    detected_at TEXT,
                    notified_at TEXT,
                    early_response_at TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO signal_clusters (topic, hazard_category, location, first_seen, last_seen, uncertainty_note) "
                "VALUES ('Cholera', 'Cholera', 'Oromia', '2025-12-29', '2025-12-29', '')"
            )
            conn.commit()
        finally:
            conn.close()

    def test_numeric_and_period_validation(self):
        self.assertEqual(phi_dhis2_sync._parse_number("1,234.5"), 1234.5)
        for raw in ("", "not-a-number", "-1", "nan", "inf"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                phi_dhis2_sync._parse_number(raw)

        self.assertEqual(phi_dhis2_sync._period_to_iso_date("2020W53"), "2020-12-28")
        with self.assertRaises(ValueError):
            phi_dhis2_sync._period_to_iso_date("2021W53")
        with self.assertRaises(ValueError):
            phi_dhis2_sync._period_to_iso_date("not-a-period")

    def test_changed_report_is_revised_instead_of_dropped_or_duplicated(self):
        first = phi_dhis2_sync.ingest_normalized_records([self.record("3")], "test", "tester")
        unchanged = phi_dhis2_sync.ingest_normalized_records([self.record("3.0")], "test", "tester")
        corrected = phi_dhis2_sync.ingest_normalized_records([self.record("4")], "test", "tester")

        self.assertEqual(first["inserted"], 1)
        self.assertEqual(unchanged["duplicates"], 1)
        self.assertEqual(corrected["corrected"], 1)
        self.assertEqual(corrected["inserted"], 0)

        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM facility_dhis2_reports").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT value_num FROM facility_dhis2_reports").fetchone()[0], 4)
            revision = conn.execute(
                "SELECT previous_value_num, replacement_value_num FROM facility_dhis2_report_revisions"
            ).fetchone()
            self.assertEqual(revision, (3, 4))
        finally:
            conn.close()

    def test_invalid_record_rolls_back_the_whole_batch(self):
        result = phi_dhis2_sync.ingest_normalized_records(
            [self.record("3"), self.record("-1", period="2026W02")],
            "test",
            "tester",
        )
        self.assertFalse(result["ok"])
        self.assertIn("record 2", result["error"])

        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM facility_dhis2_reports").fetchone()[0], 0)
        finally:
            conn.close()

    def test_corrected_values_refresh_linked_manual_signal(self):
        self.create_manual_signal()
        phi_dhis2_sync.ingest_normalized_records([self.record("3")], "test", "tester")
        result = phi_dhis2_sync.ingest_normalized_records([self.record("4")], "test", "tester")
        self.assertEqual(result["corrected"], 1)

        conn = sqlite3.connect(self.db_path)
        try:
            note = conn.execute("SELECT uncertainty_note FROM signal_clusters WHERE id = 1").fetchone()[0]
            self.assertIn("cases=4", note)
            self.assertNotIn("cases=3", note)
        finally:
            conn.close()


class PasswordRecoveryHashTests(unittest.TestCase):
    def test_new_and_legacy_recovery_hashes_are_verified(self):
        value = "recovery-secret"
        new_hash = phi_password_reset._pbkdf2_hash(value)
        self.assertTrue(phi_password_reset._pbkdf2_verify(value, new_hash))
        self.assertFalse(phi_password_reset._pbkdf2_verify("wrong", new_hash))

        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", value.encode(), salt, 100_000)
        legacy_hash = f"{salt.hex()}:{digest.hex()}"
        self.assertTrue(phi_password_reset._pbkdf2_verify(value, legacy_hash))


if __name__ == "__main__":
    unittest.main()
