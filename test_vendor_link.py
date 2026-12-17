import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from evaluate import EXAMPLES, evaluate, metrics
from vendor_link import load, resolve


def record(key, name="Copper Pine BV", **ids):
    return {"id": key, "name": name, "country": "NL", "ids": ids}


class VendorLinkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        results = resolve(EXAMPLES / "registry.json", EXAMPLES / "incoming.json")
        cls.rows = {r["row"]: r for r in results}

    def batch(self, vendors, incoming):
        with tempfile.TemporaryDirectory() as tmp:
            registry, rows = Path(tmp) / "registry.json", Path(tmp) / "rows.json"
            registry.write_text(json.dumps(vendors))
            rows.write_text(json.dumps(incoming))
            return resolve(registry, rows)

    def test_registration_is_scoped_by_country_and_tax_is_a_separate_namespace(self):
        for row, expected in [("paid", "v01"), ("border", "v03"), ("namespace", "v07")]:
            self.assertEqual(self.rows[row]["vendor"], expected)
        self.assertEqual(self.rows["abroad"]["decision"], "NO_MATCH")

    def test_shared_id_overrides_unique_registration(self):
        self.assertEqual(self.rows["both"]["decision"], "CONFLICT")
        self.assertEqual(self.rows["both"]["owners"]["tax"], ["v04", "v05"])

    def test_split_and_stale_identifiers_block_name_matches(self):
        for key, reason in [("split", "split_identifiers"), ("stale", "identifier_disagreement")]:
            self.assertEqual(self.rows[key]["decision"], "CONFLICT")
            self.assertEqual(self.rows[key]["reason"], reason)
            self.assertIsNone(self.rows[key]["vendor"])

    def test_alias_unicode_and_legal_form(self):
        for key in ["paid", "alias", "unicode"]:
            self.assertEqual(self.rows[key]["decision"], "MATCH")

    def test_uncorroborated_evidence_goes_to_review(self):
        for key in ["typo", "copied", "near", "leading", "renamed", "missing", "collision"]:
            self.assertEqual(self.rows[key]["decision"], "REVIEW")
        self.assertEqual(self.rows["leading"]["owners"], {"registration": []})
        self.assertEqual(self.rows["copied"]["suggestions"], [])
        self.assertEqual(self.rows["near"]["suggestions"][0]["vendor"], "v06")

    def test_exact_name_of_another_vendor_explains_the_disagreement(self):
        vendors = [record("first", registration="A1"),
                   dict(record("second", name="Nova Print"), aliases=["Nova Press"])]
        row, = self.batch(vendors, [record("input", name="Nova Press", registration="A1")])
        self.assertEqual(row["decision"], "REVIEW")
        self.assertEqual(row["reason"], "competing_name")
        self.assertEqual(row["suggestions"][0]["vendor"], "second")
        self.assertEqual(row["owners"]["registration"], ["first"])
        self.assertIsNone(row["vendor"])

    def test_name_limit_does_not_hide_owners(self):
        vendors = [record(f"v{i}", tax="SHARED") for i in reversed(range(5))]
        row, = self.batch(vendors, [record("input", tax="SHARED")])
        self.assertEqual(row["decision"], "CONFLICT")
        self.assertEqual(len(row["owners"]["tax"]), 5)
        self.assertEqual([s["vendor"] for s in row["suggestions"]], ["v0", "v1", "v2"])

    def test_aliases_do_not_crowd_out_alternatives(self):
        vendors = [dict(record("a"), aliases=["Copper Pine West", "Copper Pine East"]), record("b")]
        row, = self.batch(vendors, [record("input")])
        self.assertEqual([s["vendor"] for s in row["suggestions"]], ["a", "b"])
        self.assertEqual(row["decision"], "REVIEW")

    def test_registry_order_does_not_change_results(self):
        actual = self.batch(load(EXAMPLES / "registry.json")[::-1], load(EXAMPLES / "incoming.json"))
        self.assertEqual(actual, list(self.rows.values()))

    def test_invalid_records_are_rejected(self):
        for row in [record("x", name="---"), record("x", name="BV"), record("x", tax=""),
                    record("x", registration=17), record("x", other="X"), record("x", tax="UNKNOWN")]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.batch([record("v")], [row])

    def test_duplicate_input_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            self.batch([record("v")], [record("x"), record("x")])

    def test_cli_rejects_duplicate_json_fields_without_partial_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "invalid.json"
            path.write_text('[{"id":"x","id":"y"}]')
            result = subprocess.run([sys.executable, "vendor_link.py", EXAMPLES / "registry.json", path],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("duplicate JSON key", result.stderr)
            self.assertFalse(result.stdout)

    def test_cli_omits_raw_identifiers(self):
        result = subprocess.check_output([sys.executable, "vendor_link.py", EXAMPLES / "registry.json",
                                          EXAMPLES / "incoming.json"], text=True)
        self.assertNotIn("0017", result)
        self.assertNotIn("T91", result)
        self.assertEqual([json.loads(line) for line in result.splitlines()], list(self.rows.values()))

    def test_benchmark(self):
        report = evaluate()
        self.assertEqual(report["linked"], 16)
        self.assertEqual(report["first_identifier"]["false_links"], ["split", "copied"])
        self.assertEqual(report["best_name"]["false_links"], ["collision"])
        self.assertEqual(report["guarded"], {"correct": 6, "false_links": [], "precision": 1, "recall": 0.375})
        self.assertEqual(report["name_recall_at_3"], 0.938)

    def test_all_abstentions_have_undefined_precision(self):
        result = metrics(list(self.rows.values()), load(EXAMPLES / "labels.json"), lambda _: None)
        self.assertIsNone(result["precision"])
        self.assertEqual(result["recall"], 0)
