import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_remediation_pr as g  # noqa: E402

REGISTER = """# Register

| ID | Scope | Description | Monthly | Annual | Effort | Risk | Status | Evidence |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **OPT-001** | Azure (`dev-app`) | Rightsize VMs from `Standard_D4s_v5` to `Standard_B2ls_v2` based on P95 | `$190.00` | `$2,280.00` | Low | Low | **Approved** | diff |
| **OPT-005** | Multi-Cloud (`prod`) | Purchase 1-Year Savings Plan | `$450.00` | `$5,400.00` | Low | Low | **Identified** | model |
| **OPT-009** | Azure | Rightsize something vaguely | `$1.00` | `$12.00` | Low | Low | **Identified** | x |
"""

TF = '''locals {
  common_tags = {
    Environment = "dev"
    Owner       = "platform-team"
    CostCenter  = "CC-4100"
  }
}

resource "azurerm_linux_virtual_machine" "vm" {
  name                       = "vm-app-dev-01"
  size                       = "Standard_D4s_v5"
  allow_extension_operations = false

  os_disk {
    caching = "ReadWrite"
    size    = "Standard_D4s_v5"
  }

  tags = local.common_tags
}

resource "azurerm_key_vault" "kv" {
  purge_protection_enabled = true
  sku_name                 = "standard"
  size                     = "Standard_D4s_v5"
  tags = {
    Environment = "prod"
    Owner       = "platform-team"
    CostCenter  = "CC-4100"
  }
}
'''


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = g.main(argv)
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.register = self.dir / "register.md"
        self.register.write_text(REGISTER, encoding="utf-8")
        self.tf_dir = self.dir / "tf"
        self.tf_dir.mkdir(exist_ok=True)
        self.tf = self.tf_dir / "main.tf"
        self.tf.write_text(TF, encoding="utf-8")

    def args(self, *extra, opp="OPT-001"):
        return ["--opportunity-id", opp, "--register", str(self.register), "--tf-dir", str(self.tf_dir), *extra]


class ParsingTests(unittest.TestCase):
    def test_parses_rows(self):
        opps = g.parse_register(REGISTER)
        self.assertEqual([o.id for o in opps], ["OPT-001", "OPT-005", "OPT-009"])
        self.assertEqual(opps[0].monthly_savings, "$190.00")
        self.assertEqual(opps[0].status, "Approved")

    def test_ignores_header_and_separator(self):
        self.assertEqual(g.parse_register("| ID | a |\n| :--- | :--- |\n"), [])

    def test_extract_resize(self):
        opp = g.parse_register(REGISTER)[0]
        self.assertEqual(g.extract_resize(opp), ("Standard_D4s_v5", "Standard_B2ls_v2"))

    def test_not_automatable(self):
        opps = g.parse_register(REGISTER)
        for opp in opps[1:]:
            with self.assertRaises(g.RemediationError):
                g.extract_resize(opp)

    def test_real_register_parses_and_opt001_is_automatable(self):
        opps = g.parse_register(g.DEFAULT_REGISTER.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(opps), 5)
        self.assertEqual(g.extract_resize(g.find_opportunity(opps, "opt-001")), ("Standard_D4s_v5", "Standard_B2ls_v2"))

    def test_unknown_id(self):
        with self.assertRaises(g.RemediationError):
            g.find_opportunity(g.parse_register(REGISTER), "OPT-404")


class CliTests(Base):
    def test_dry_run_prints_unified_diff_and_writes_nothing(self):
        code, out, _ = run(self.args("--dry-run"))
        self.assertEqual(code, 0)
        self.assertIn("--- a/main.tf", out)
        self.assertIn("+++ b/main.tf", out)
        self.assertIn('-  size                       = "Standard_D4s_v5"', out)
        self.assertIn('+  size                       = "Standard_B2ls_v2"', out)
        self.assertEqual(self.tf.read_text(encoding="utf-8"), TF)

    def test_default_mode_is_dry_run(self):
        code, _, _ = run(self.args())
        self.assertEqual(code, 0)
        self.assertEqual(self.tf.read_text(encoding="utf-8"), TF)

    def test_apply_only_changes_vm_top_level_size(self):
        self.assertEqual(run(self.args("--apply"))[0], 0)
        new = self.tf.read_text(encoding="utf-8")
        self.assertIn('size                       = "Standard_B2ls_v2"', new)
        # nested os_disk block and non-VM resource are untouched
        self.assertEqual(new.count("Standard_D4s_v5"), 2)
        self.assertEqual(new.count("Standard_B2ls_v2"), 1)

    def test_apply_is_idempotent(self):
        run(self.args("--apply"))
        first = self.tf.read_text(encoding="utf-8")
        code, out, _ = run(self.args("--apply"))
        self.assertEqual(code, 0)
        self.assertIn("Nothing to change", out)
        self.assertEqual(self.tf.read_text(encoding="utf-8"), first)

    def test_dry_run_after_apply_has_no_diff(self):
        run(self.args("--apply"))
        code, out, _ = run(self.args("--dry-run"))
        self.assertEqual(code, 0)
        self.assertNotIn("---", out)

    def test_dora_nis2_and_tags_preserved(self):
        run(self.args("--apply"))
        new = self.tf.read_text(encoding="utf-8")
        for needle in (
            'Environment = "prod"',
            'Owner       = "platform-team"',
            'CostCenter  = "CC-4100"',
            "allow_extension_operations = false",
            "purge_protection_enabled = true",
        ):
            self.assertIn(needle, new)
        self.assertEqual(new.count("tags"), TF.count("tags"))
        self.assertEqual(g._strip_size_lines(TF), g._strip_size_lines(new))

    def test_output_patch(self):
        patch = self.dir / "fix.patch"
        run(self.args("--output-patch", str(patch)))
        self.assertIn("+++ b/main.tf", patch.read_text(encoding="utf-8"))
        self.assertEqual(self.tf.read_text(encoding="utf-8"), TF)

    def test_output_patch_empty_when_nothing_to_change(self):
        run(self.args("--apply"))
        patch = self.dir / "fix.patch"
        run(self.args("--output-patch", str(patch)))
        self.assertEqual(patch.read_text(encoding="utf-8"), "")

    def test_not_automatable_exit_1(self):
        code, _, err = run(self.args(opp="OPT-005"))
        self.assertEqual(code, 1)
        self.assertIn("not automatable", err)

    def test_unknown_id_exit_1(self):
        self.assertEqual(run(self.args(opp="OPT-404"))[0], 1)

    def test_missing_register_exit_2(self):
        code, _, err = run(["--opportunity-id", "OPT-001", "--register", str(self.dir / "nope.md")])
        self.assertEqual(code, 2)
        self.assertIn("Register not found", err)

    def test_missing_tf_dir_exit_2(self):
        code, _, _ = run(self.args() + ["--tf-dir", str(self.dir / "nope")])
        self.assertEqual(code, 2)

    def test_apply_and_dry_run_are_mutually_exclusive(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            g.main(self.args("--apply", "--dry-run"))

    def test_no_matching_vm_is_noop(self):
        self.tf.write_text(TF.replace('size                       = "Standard_D4s_v5"', 'size = "Standard_F2"'), encoding="utf-8")
        code, out, _ = run(self.args("--apply"))
        self.assertEqual(code, 0)
        self.assertIn("Nothing to change", out)


class SafetyTests(unittest.TestCase):
    def test_guard_rejects_tag_change(self):
        with self.assertRaises(g.RemediationError):
            g.assert_governance_preserved(TF, TF.replace("CC-4100", "CC-9999"))

    def test_guard_rejects_removed_tag(self):
        with self.assertRaises(g.RemediationError):
            g.assert_governance_preserved(TF, TF.replace("  tags = local.common_tags\n", ""))

    def test_guard_rejects_compliance_change(self):
        with self.assertRaises(g.RemediationError):
            g.assert_governance_preserved(TF, TF.replace("purge_protection_enabled = true", "purge_protection_enabled = false"))

    def test_windows_vm_and_inline_comment_supported(self):
        src = 'resource "azurerm_windows_virtual_machine" "w" {\n  size = "A" # keep\n}\n'
        new, n = g.rewrite_vm_size(src, "A", "B")
        self.assertEqual(n, 1)
        self.assertIn('size = "B" # keep', new)

    def test_crlf_preserved(self):
        src = 'resource "azurerm_linux_virtual_machine" "v" {\r\n  size = "A"\r\n}\r\n'
        new, _ = g.rewrite_vm_size(src, "A", "B")
        self.assertEqual(new, src.replace('"A"', '"B"'))

    def test_identical_sizes_rejected(self):
        opp = g.Opportunity("OPT-1", "s", "Rightsize from `A` to `A`", "$1", "Identified")
        with self.assertRaises(g.RemediationError):
            g.extract_resize(opp)

    def test_repo_azure_main_tf_is_already_remediated(self):
        # OPT-001 is Realised: the real azure/ code must already use the target size.
        changes = g.plan_changes(g.DEFAULT_TF_DIR, "Standard_D4s_v5", "Standard_B2ls_v2", "nonprod")
        self.assertEqual(changes, {})


class TestRegressionEdgeCases(Base):
    def test_nested_block_size_attribute_is_not_rewritten(self):
        src = (
            'resource "azurerm_linux_virtual_machine" "app" { # prod vm\n'
            '  name = "vm-app"\n'
            '  size = "Standard_D4s_v5"\n'
            '  os_disk {\n'
            '    size = "Standard_D4s_v5"\n'
            '  }\n'
            '}\n'
        )
        new, changed = g.rewrite_vm_size(src, "Standard_D4s_v5", "Standard_B2ls_v2")
        self.assertEqual(changed, 1)
        self.assertIn('  size = "Standard_B2ls_v2"\n', new)
        self.assertIn('    size = "Standard_D4s_v5"\n', new)

    def test_non_vm_resource_with_same_size_is_ignored(self):
        src = (
            'resource "azurerm_managed_disk" "data" {\n'
            '  name = "disk-1"\n'
            '  size = "Standard_D4s_v5"\n'
            '}\n'
        )
        new, changed = g.rewrite_vm_size(src, "Standard_D4s_v5", "Standard_B2ls_v2")
        self.assertEqual(changed, 0)
        self.assertEqual(new, src)

    def test_noop_run_exits_0_and_writes_empty_patch(self):
        root = Path(self._tmp.name)
        reg = root / "register.md"
        reg.write_text(REGISTER, encoding="utf-8")
        tf_dir = root / "tf"
        tf_dir.mkdir(exist_ok=True)
        (tf_dir / "main.tf").write_text(
            'resource "azurerm_linux_virtual_machine" "app" {\n  size = "Standard_B2ls_v2"\n}\n',
            encoding="utf-8",
        )
        patch_out = root / "noop.patch"
        rc, _, _ = run([
            "--opportunity-id", "OPT-001",
            "--register", str(reg),
            "--tf-dir", str(tf_dir),
            "--output-patch", str(patch_out),
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(patch_out.read_text(encoding="utf-8"), "")

    def test_bold_and_lowercase_opportunity_id_lookup_is_case_insensitive(self):
        opps = g.parse_register(
            "| **OPT-042** | `azure/` | Rightsize VM from `Standard_D4s_v5` to `Standard_B2ls_v2` | `$40` | `$480` | Low | Low | Identified |\n"
        )
        opp = g.find_opportunity(opps, "opt-042")
        self.assertEqual(opp.id, "OPT-042")




class ManagedDiskRemediationTests(unittest.TestCase):
    DISK_REGISTER = """# Register

| ID | Scope | Description | Monthly | Annual | Effort | Risk | Status | Evidence |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **OPT-006** | Azure (`dev-storage`) | Rightsize managed disk SKU from `Premium_LRS` to `StandardSSD_LRS` for non-prod disks | `$85.00` | `$1,020.00` | Low | Low | **Approved** | IOPS |
| **OPT-007** | Azure (`dev-storage`) | Rightsize managed disk SKU from `Premium_LRS` to `UltraSSD_Invalid` | `$10.00` | `$120.00` | Low | Low | **Identified** | test |
"""

    DISK_TF = '''locals {
  common_tags = {
    Environment = "dev"
    Owner       = "platform-team"
    CostCenter  = "CC-4100"
  }
}

resource "azurerm_managed_disk" "data" {
  name                 = "disk-data-dev-01"
  location             = "westeurope"
  resource_group_name  = "rg-dev"
  storage_account_type = "Premium_LRS"
  create_option        = "Empty"
  disk_size_gb         = 128
  tags                 = local.common_tags
}

resource "azurerm_linux_virtual_machine" "vm" {
  name                       = "vm-app-prod-01"
  size                       = "Standard_B2ls_v2"
  allow_extension_operations = false

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "Premium_LRS"
  }

  tags = {
    Environment = "prod"
    Owner       = "platform-team"
    CostCenter  = "CC-4100"
  }
}

resource "azurerm_key_vault" "kv" {
  purge_protection_enabled = true
  sku_name                 = "standard"
  tags                     = local.common_tags
}
'''

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.register = self.dir / "register.md"
        self.register.write_text(self.DISK_REGISTER, encoding="utf-8")
        self.tf_dir = self.dir / "tf"
        self.tf_dir.mkdir(exist_ok=True)
        self.tf = self.tf_dir / "main.tf"
        self.tf.write_text(self.DISK_TF, encoding="utf-8")

    def args(self, *extra, opp="OPT-006"):
        return ["--opportunity-id", opp, "--register", str(self.register), "--tf-dir", str(self.tf_dir), *extra]

    def test_extract_disk_sku_remediation_and_reject_invalid_sku(self):
        opps = g.parse_register(self.DISK_REGISTER)
        action = g.extract_remediation(opps[0])
        self.assertEqual(action, g.RemediationAction("disk_sku", "Premium_LRS", "StandardSSD_LRS"))
        with self.assertRaises(g.RemediationError):
            g.extract_remediation(opps[1])

    def test_apply_rewrites_only_managed_disk_top_level_sku(self):
        code, out, _ = run(self.args("--apply"))
        self.assertEqual(code, 0)
        self.assertIn("rightsize disk SKU Premium_LRS -> StandardSSD_LRS", out)
        new = self.tf.read_text(encoding="utf-8")
        self.assertIn('  storage_account_type = "StandardSSD_LRS"\n', new)
        # Nested VM os_disk.storage_account_type must remain untouched
        self.assertIn('    storage_account_type = "Premium_LRS"\n', new)
        self.assertEqual(g._strip_attr_lines(self.DISK_TF, "storage_account_type"), g._strip_attr_lines(new, "storage_account_type"))

    def test_disk_apply_is_idempotent_and_preserves_governance(self):
        run(self.args("--apply"))
        first = self.tf.read_text(encoding="utf-8")
        for needle in (
            'Environment = "prod"',
            'Owner       = "platform-team"',
            'CostCenter  = "CC-4100"',
            "allow_extension_operations = false",
            "purge_protection_enabled = true",
        ):
            self.assertIn(needle, first)
        code, out, _ = run(self.args("--apply"))
        self.assertEqual(code, 0)
        self.assertIn("Nothing to change", out)
        self.assertEqual(self.tf.read_text(encoding="utf-8"), first)

    def test_guard_rejects_non_disk_attribute_change(self):
        with self.assertRaises(g.RemediationError):
            g.assert_governance_preserved(
                self.DISK_TF,
                self.DISK_TF.replace("disk_size_gb         = 128", "disk_size_gb         = 64"),
                attribute_name="storage_account_type",
            )

    def test_real_register_opt006_is_automatable_and_noop_on_repo(self):
        opps = g.parse_register(g.DEFAULT_REGISTER.read_text(encoding="utf-8"))
        action = g.extract_remediation(g.find_opportunity(opps, "OPT-006"))
        self.assertEqual(action, g.RemediationAction("disk_sku", "Premium_LRS", "StandardSSD_LRS"))
        self.assertEqual(g.plan_action_changes(g.DEFAULT_TF_DIR, action), {})



class ScopeSafetyTests(unittest.TestCase):
    """P5.1: environment must be proven, and the target must be unambiguous."""

    ROW = ("| **OPT-001** | Azure (`{scope}`) | Rightsize VMs from `Standard_D4s_v5` to `Standard_B2ls_v2` {extra}"
           "| `$1` | `$12` | Low | Low | **Approved** | x |\n")

    @staticmethod
    def locals_(env):
        return f'locals {{\n  common_tags = {{\n    Environment = "{env}"\n    Owner = "t"\n    CostCenter = "C"\n  }}\n}}\n\n'

    @staticmethod
    def vm(name, tags="  tags = local.common_tags\n"):
        return (f'resource "azurerm_linux_virtual_machine" "{name}" {{\n  name = "{name}"\n'
                f'  size = "Standard_D4s_v5"\n{tags}}}\n\n')

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.register = self.dir / "register.md"
        self.tf_dir = self.dir / "tf"
        self.tf_dir.mkdir()
        self.tf = self.tf_dir / "main.tf"

    def go(self, tf_text, scope="dev-app", extra="for dev ", *flags):
        self.register.write_text(self.ROW.format(scope=scope, extra=extra), encoding="utf-8")
        self.tf.write_text(tf_text, encoding="utf-8")
        self.before = tf_text
        return run(["--opportunity-id", "OPT-001", "--register", str(self.register),
                    "--tf-dir", str(self.tf_dir), *flags])

    # --- negative ---
    def test_missing_environment_is_blocked_without_patch(self):
        patch = self.dir / "x.patch"
        code, out, err = self.go(self.locals_("dev") + self.vm("a"), "app", "", "--apply",
                                 "--output-patch", str(patch))
        self.assertEqual(code, 1)
        self.assertIn("BLOCKED", err)
        self.assertNotIn("+++", out)
        self.assertFalse(patch.exists())
        self.assertEqual(self.tf.read_text(encoding="utf-8"), self.before)

    def test_plan_action_changes_requires_environment(self):
        self.tf.write_text(self.locals_("dev") + self.vm("a"), encoding="utf-8")
        action = g.RemediationAction("vm_size", "Standard_D4s_v5", "Standard_B2ls_v2")
        with self.assertRaises(g.RemediationError):
            g.plan_action_changes(self.tf_dir, action)

    def test_dev_opportunity_never_modifies_prod_via_common_tags(self):
        text = self.locals_("prod") + self.vm("vm_app_prod_01")
        code, out, _ = self.go(text, "dev-app", "for dev ", "--apply")
        self.assertEqual(code, 0)
        self.assertIn("Nothing to change", out)
        self.assertEqual(self.tf.read_text(encoding="utf-8"), text)

    def test_unprovable_environment_is_blocked(self):
        for text in (self.vm("a", tags=""), self.locals_("dev") + self.vm("a", tags="  tags = var.tags\n")):
            code, _, err = self.go(text, "dev-app", "for dev ", "--apply")
            self.assertEqual(code, 1, text)
            self.assertIn("BLOCKED", err)
            self.assertEqual(self.tf.read_text(encoding="utf-8"), text)

    def test_conflicting_common_tags_definitions_are_unprovable(self):
        text = self.locals_("dev") + self.locals_("prod") + self.vm("a")
        code, _, err = self.go(text, "dev-app", "for dev ", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("BLOCKED", err)

    def test_ambiguous_dev_targets_fail(self):
        text = self.locals_("dev") + self.vm("a") + self.vm("b")
        code, _, err = self.go(text, "dev-app", "for dev ", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("AMBIGUOUS_TARGET", err)
        self.assertEqual(self.tf.read_text(encoding="utf-8"), text)
        with self.assertRaises(g.AmbiguousTargetError):
            g.plan_changes(self.tf_dir, "Standard_D4s_v5", "Standard_B2ls_v2", "nonprod")

    def test_ambiguity_across_files_fails(self):
        (self.tf_dir / "other.tf").write_text(self.vm("b"), encoding="utf-8")
        code, _, err = self.go(self.locals_("dev") + self.vm("a"), "dev-app", "for dev ", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("AMBIGUOUS_TARGET", err)

    # --- positive ---
    def test_single_dev_resolved_through_common_tags_is_rewritten(self):
        code, out, _ = self.go(self.locals_("dev") + self.vm("a"), "dev-app", "for dev ", "--apply")
        self.assertEqual(code, 0)
        new = self.tf.read_text(encoding="utf-8")
        self.assertIn('size = "Standard_B2ls_v2"', new)
        self.assertNotIn("Standard_D4s_v5", new)

    def test_explicit_target_address_resolves_ambiguity(self):
        text = self.locals_("dev") + self.vm("a") + self.vm("b")
        code, _, _ = self.go(text, "dev-app", "for dev ", "--apply",
                             "--target-address", "azurerm_linux_virtual_machine.b")
        self.assertEqual(code, 0)
        new = self.tf.read_text(encoding="utf-8")
        self.assertEqual(new.count("Standard_B2ls_v2"), 1)
        self.assertEqual(new.count("Standard_D4s_v5"), 1)
        self.assertLess(new.index("Standard_D4s_v5"), new.index("Standard_B2ls_v2"))

    def test_only_dev_resource_changes_when_prod_shares_sku(self):
        prod = self.vm("p", tags='  tags = { Environment = "prod" }\n')
        code, _, _ = self.go(self.locals_("dev") + self.vm("d") + prod, "dev-app", "for dev ", "--apply")
        self.assertEqual(code, 0)
        new = self.tf.read_text(encoding="utf-8")
        self.assertIn(prod, new)
        self.assertEqual(new.count("Standard_B2ls_v2"), 1)


if __name__ == "__main__":
    unittest.main()
