import csv
import json
import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import config
from main import run_pipeline


class TestEndToEnd(unittest.TestCase):
    def test_sample_37_cases_exact_allocations(self):
        out_path = CODE_DIR / "tests" / "_tmp_sample_out.csv"
        try:
            summary = run_pipeline(config.SAMPLE_MARKETING_REQUESTS_CSV, out_path, use_llm=False)
            self.assertEqual(summary["total_requests"], 37)
            self.assertEqual(summary["validation_error_cases"], 0)

            with open(config.SAMPLE_OUTPUT_CSV, encoding="utf-8") as f:
                ref = {r["case_id"]: r for r in csv.DictReader(f)}
            with open(out_path, encoding="utf-8") as f:
                gen = {r["case_id"]: r for r in csv.DictReader(f)}

            self.assertEqual(set(ref.keys()), set(gen.keys()))
            for cid in ref:
                ra = sorted(
                    (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
                    for a in json.loads(ref[cid]["allocations_json"])
                )
                ga = sorted(
                    (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
                    for a in json.loads(gen[cid]["allocations_json"])
                )
                self.assertEqual(ra, ga, f"Allocation mismatch on {cid}")
        finally:
            if out_path.exists():
                out_path.unlink()


if __name__ == "__main__":
    unittest.main()
