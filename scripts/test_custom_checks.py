"""Unit and HCL integration tests for Checkov custom_checks/ rules."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REQUIRE_CHECKOV = os.environ.get("REQUIRE_CHECKOV", "").strip().lower() in {"1", "true", "yes"}

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from checkov.common.models.enums import CheckResult
    from custom_checks.dora_nis2_resilience import (
        DoraAzureKeyVaultResilienceCheck,
        DoraRdsBackupAndEncryptionCheck,
    )
except ModuleNotFoundError:
    CheckResult = None
    DoraAzureKeyVaultResilienceCheck = None
    DoraRdsBackupAndEncryptionCheck = None

CUSTOM_CHECKS_DIR = REPO_ROOT / "custom_checks"


@unittest.skipIf(CheckResult is None and not REQUIRE_CHECKOV, "checkov package not installed")
class TestDoraResiliencePythonChecks(unittest.TestCase):
    def test_rds_check_passes_when_encrypted_and_retention_at_least_7(self):
        check = DoraRdsBackupAndEncryptionCheck()
        conf = {"storage_encrypted": [True], "backup_retention_period": [7]}
        self.assertEqual(check.scan_resource_conf(conf), CheckResult.PASSED)

    def test_rds_check_fails_when_unencrypted_or_short_retention(self):
        check = DoraRdsBackupAndEncryptionCheck()
        self.assertEqual(
            check.scan_resource_conf({"storage_encrypted": [False], "backup_retention_period": [7]}),
            CheckResult.FAILED,
        )
        self.assertEqual(
            check.scan_resource_conf({"storage_encrypted": [True], "backup_retention_period": [6]}),
            CheckResult.FAILED,
        )

    def test_key_vault_check_passes_with_purge_retention_and_deny_acl(self):
        check = DoraAzureKeyVaultResilienceCheck()
        conf = {
            "purge_protection_enabled": [True],
            "soft_delete_retention_days": [7],
            "network_acls": [{"default_action": ["Deny"]}],
        }
        self.assertEqual(check.scan_resource_conf(conf), CheckResult.PASSED)

    def test_key_vault_check_fails_when_any_guardrail_missing(self):
        check = DoraAzureKeyVaultResilienceCheck()
        self.assertEqual(
            check.scan_resource_conf(
                {
                    "purge_protection_enabled": [False],
                    "soft_delete_retention_days": [30],
                    "network_acls": [{"default_action": ["Deny"]}],
                }
            ),
            CheckResult.FAILED,
        )
        self.assertEqual(
            check.scan_resource_conf(
                {
                    "purge_protection_enabled": [True],
                    "soft_delete_retention_days": [3],
                    "network_acls": [{"default_action": ["Deny"]}],
                }
            ),
            CheckResult.FAILED,
        )
        self.assertEqual(
            check.scan_resource_conf(
                {
                    "purge_protection_enabled": [True],
                    "soft_delete_retention_days": [30],
                    "network_acls": [{"default_action": ["Allow"]}],
                }
            ),
            CheckResult.FAILED,
        )


@unittest.skipUnless(shutil.which("checkov") or REQUIRE_CHECKOV, "checkov CLI not installed")
class TestFinOpsTagYamlChecks(unittest.TestCase):
    def _run_checkov_on_hcl(self, hcl: str, check_id: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmpdir:
            tf_path = Path(tmpdir) / "main.tf"
            tf_path.write_text(hcl, encoding="utf-8")
            return subprocess.run(
                [
                    "checkov",
                    "-d",
                    str(tmpdir),
                    "--external-checks-dir",
                    str(CUSTOM_CHECKS_DIR),
                    "--check",
                    check_id,
                    "--quiet",
                    "--compact",
                ],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_aws_rds_fails_without_mandatory_tags_and_passes_with_tags(self):
        bad_hcl = '''
resource "aws_db_instance" "untagged" {
  identifier     = "db-1"
  engine         = "postgres"
  instance_class = "db.t4g.micro"
  tags = {
    Environment = "prod"
    Owner       = "team-a"
  }
}
'''
        res_bad = self._run_checkov_on_hcl(bad_hcl, "CKV2_FINOPS_001")
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertIn("CKV2_FINOPS_001", res_bad.stdout)

        good_hcl = '''
resource "aws_db_instance" "tagged" {
  identifier     = "db-1"
  engine         = "postgres"
  instance_class = "db.t4g.micro"
  tags = {
    Environment = "prod"
    Owner       = "team-a"
    CostCenter  = "CC-100"
  }
}
'''
        res_good = self._run_checkov_on_hcl(good_hcl, "CKV2_FINOPS_001")
        self.assertEqual(res_good.returncode, 0)

    def test_azure_storage_and_key_vault_fail_without_mandatory_tags(self):
        bad_hcl = '''
resource "azurerm_storage_account" "untagged_sa" {
  name                     = "stfinopsuntagged01"
  resource_group_name      = "rg-test"
  location                 = "westeurope"
  account_tier             = "Standard"
  account_replication_type = "LRS"
}

resource "azurerm_key_vault" "untagged_kv" {
  name                = "kv-finops-untagged"
  location            = "westeurope"
  resource_group_name = "rg-test"
  tenant_id           = "00000000-0000-0000-0000-000000000000"
  sku_name            = "standard"
}
'''
        res_bad = self._run_checkov_on_hcl(bad_hcl, "CKV2_FINOPS_002")
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertIn("CKV2_FINOPS_002", res_bad.stdout)

    def test_azure_network_resources_fail_without_mandatory_tags(self):
        bad_hcl = '''
resource "azurerm_virtual_network" "untagged_vnet" {
  name                = "vnet-finops-untagged"
  address_space       = ["10.99.0.0/16"]
  location            = "westeurope"
  resource_group_name = "rg-test"
}

resource "azurerm_private_endpoint" "untagged_pe" {
  name                = "pe-finops-untagged"
  location            = "westeurope"
  resource_group_name = "rg-test"
  subnet_id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Network/virtualNetworks/vnet/subnets/snet"

  private_service_connection {
    name                           = "psc-untagged"
    private_connection_resource_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Storage/storageAccounts/sttest"
    is_manual_connection           = false
    subresource_names              = ["blob"]
  }
}
'''
        res_bad = self._run_checkov_on_hcl(bad_hcl, "CKV2_FINOPS_002")
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertIn("CKV2_FINOPS_002", res_bad.stdout)
        self.assertIn("azurerm_virtual_network.untagged_vnet", res_bad.stdout)
        self.assertIn("azurerm_private_endpoint.untagged_pe", res_bad.stdout)

    def test_azure_network_resources_pass_with_mandatory_tags(self):
        good_hcl = '''
resource "azurerm_virtual_network" "tagged_vnet" {
  name                = "vnet-finops-tagged"
  address_space       = ["10.99.0.0/16"]
  location            = "westeurope"
  resource_group_name = "rg-test"
  tags = {
    Environment = "prod"
    Owner       = "finops-platform"
    CostCenter  = "CC-1001"
  }
}

resource "azurerm_private_endpoint" "tagged_pe" {
  name                = "pe-finops-tagged"
  location            = "westeurope"
  resource_group_name = "rg-test"
  subnet_id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Network/virtualNetworks/vnet/subnets/snet"

  private_service_connection {
    name                           = "psc-tagged"
    private_connection_resource_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Storage/storageAccounts/sttest"
    is_manual_connection           = false
    subresource_names              = ["blob"]
  }

  tags = {
    Environment = "prod"
    Owner       = "finops-platform"
    CostCenter  = "CC-1001"
  }
}
'''
        res_good = self._run_checkov_on_hcl(good_hcl, "CKV2_FINOPS_002")
        self.assertEqual(res_good.returncode, 0, msg=res_good.stdout + res_good.stderr)

    def test_azure_network_interface_requires_all_mandatory_tags(self):
        partial_hcl = '''
resource "azurerm_network_interface" "partial_nic" {
  name                = "nic-finops-partial"
  location            = "westeurope"
  resource_group_name = "rg-test"

  ip_configuration {
    name                          = "internal"
    subnet_id                     = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Network/virtualNetworks/vnet/subnets/snet"
    private_ip_address_allocation = "Dynamic"
  }

  tags = {
    Environment = "prod"
    Owner       = "finops-platform"
  }
}
'''
        res_bad = self._run_checkov_on_hcl(partial_hcl, "CKV2_FINOPS_002")
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertIn("CKV2_FINOPS_002", res_bad.stdout)
        self.assertIn("azurerm_network_interface.partial_nic", res_bad.stdout)

        good_hcl = '''
resource "azurerm_network_interface" "tagged_nic" {
  name                = "nic-finops-tagged"
  location            = "westeurope"
  resource_group_name = "rg-test"

  ip_configuration {
    name                          = "internal"
    subnet_id                     = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Network/virtualNetworks/vnet/subnets/snet"
    private_ip_address_allocation = "Dynamic"
  }

  tags = {
    Environment = "prod"
    Owner       = "finops-platform"
    CostCenter  = "CC-1001"
  }
}
'''
        res_good = self._run_checkov_on_hcl(good_hcl, "CKV2_FINOPS_002")
        self.assertEqual(res_good.returncode, 0, msg=res_good.stdout + res_good.stderr)

    def test_azure_network_security_group_requires_all_mandatory_tags(self):
        partial_hcl = '''
resource "azurerm_network_security_group" "partial_nsg" {
  name                = "nsg-finops-partial"
  location            = "westeurope"
  resource_group_name = "rg-test"

  tags = {
    Environment = "prod"
    Owner       = "finops-platform"
  }
}
'''
        res_bad = self._run_checkov_on_hcl(partial_hcl, "CKV2_FINOPS_002")
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertIn("CKV2_FINOPS_002", res_bad.stdout)
        self.assertIn("azurerm_network_security_group.partial_nsg", res_bad.stdout)

        good_hcl = '''
resource "azurerm_network_security_group" "tagged_nsg" {
  name                = "nsg-finops-tagged"
  location            = "westeurope"
  resource_group_name = "rg-test"

  tags = {
    Environment = "prod"
    Owner       = "finops-platform"
    CostCenter  = "CC-1001"
  }
}
'''
        res_good = self._run_checkov_on_hcl(good_hcl, "CKV2_FINOPS_002")
        self.assertEqual(res_good.returncode, 0, msg=res_good.stdout + res_good.stderr)

    def test_gcp_compute_instance_fails_without_mandatory_labels(self):
        bad_hcl = '''
resource "google_compute_instance" "unlabeled" {
  name         = "vm-test"
  machine_type = "e2-micro"
  zone         = "europe-central2-a"
  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
    }
  }
  network_interface {
    network = "default"
  }
}
'''
        res_bad = self._run_checkov_on_hcl(bad_hcl, "CKV2_FINOPS_003")
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertIn("CKV2_FINOPS_003", res_bad.stdout)


if __name__ == "__main__":
    unittest.main()
