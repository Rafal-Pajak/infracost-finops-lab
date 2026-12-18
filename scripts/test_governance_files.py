import json
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOV = ROOT / "governance"


def load(name):
    return json.loads((GOV / name).read_text(encoding="utf-8"))


class GovernanceFilesTests(unittest.TestCase):
    def setUp(self):
        self.schema = load("exception-schema.json")
        self.exc_schema = self.schema["$defs"]["exception"]
        self.registry = load("exceptions.json")
        self.catalog = load("control-catalog.json")

    def test_registry_conforms_to_schema(self):
        self.assertEqual(self.registry["schema"], "PolicyExceptions/v1")
        self.assertEqual(set(self.registry), set(self.schema["required"]))
        props = self.exc_schema["properties"]
        for e in self.registry["exceptions"]:
            self.assertEqual(set(e), set(self.exc_schema["required"]), e.get("exception_id"))
            for key, spec in props.items():
                value = e[key]
                self.assertIsInstance(value, str)
                if "pattern" in spec:
                    self.assertRegex(value, spec["pattern"], key)
                if "enum" in spec:
                    self.assertIn(value, spec["enum"], key)
                if "minLength" in spec:
                    self.assertGreaterEqual(len(value), spec["minLength"], key)

    def test_exception_ids_are_unique(self):
        ids = [e["exception_id"] for e in self.registry["exceptions"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_no_self_approval_in_registry(self):
        for e in self.registry["exceptions"]:
            self.assertNotEqual(e["owner"], e["approved_by"], e["exception_id"])

    def test_exceptions_reference_waivable_catalog_policies(self):
        controls = {c["policy_id"]: c for c in self.catalog["controls"]}
        self.assertEqual(len(controls), len(self.catalog["controls"]), "duplicate catalog policy_id")
        for e in self.registry["exceptions"]:
            self.assertIn(e["policy_id"], controls)
            self.assertIs(controls[e["policy_id"]]["waivable"], True, e["exception_id"])

    def test_catalog_covers_rego_policy_ids_and_nonwaivable_meta_controls(self):
        controls = {c["policy_id"]: c for c in self.catalog["controls"]}
        rego_ids = set()
        for path in (ROOT / "policies").glob("*.rego"):
            if not path.name.endswith("_test.rego"):
                rego_ids |= set(re.findall(r"\[(FINOPS-[A-Z]+-\d+)\]", path.read_text(encoding="utf-8")))
        self.assertLessEqual(rego_ids, set(controls))
        for meta in ("INPUT-VALIDATION", "ENV-SCOPE", "EVAL-COMPLETENESS"):
            self.assertIs(controls[meta]["waivable"], False)

    def test_checked_in_registry_has_no_expired_exception(self):
        # Intentional time-based gate: CI fails once an exception outlives its expires_at, forcing cleanup.
        now = datetime.now(timezone.utc)
        for e in self.registry["exceptions"]:
            expiry = datetime.fromisoformat(e["expires_at"].replace("Z", "+00:00"))
            self.assertGreater(expiry, now, f"{e['exception_id']} expired {e['expires_at']}; renew or remove it")


if __name__ == "__main__":
    unittest.main()
