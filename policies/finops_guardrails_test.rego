package infracost_test

import rego.v1

import data.infracost

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

# Infracost CLI v2 style (Rule 1A): flat/nested objects carrying resourceType + name.
v2_input(cost) := {"resources": [{
  "resourceType": "aws_instance",
  "name": "aws_instance.web",
  "monthlyCost": cost,
}]}

# Infracost breakdown style (Rule 1B): projects[].breakdown.resources[].
breakdown_input(cost) := {"projects": [{
  "name": "lab-project",
  "breakdown": {"resources": [{
    "name": "aws_instance.web",
    "monthlyCost": cost,
  }]},
}]}

# Same as breakdown_input, but the resource also carries resourceType, which is
# the shape that could be matched by BOTH Rule 1A (walk) and Rule 1B.
breakdown_input_typed(cost) := {"projects": [{
  "name": "lab-project",
  "breakdown": {"resources": [{
    "name": "aws_instance.web",
    "resourceType": "aws_instance",
    "monthlyCost": cost,
  }]},
}]}

# Project-level budget (Rule 2). Each resource is cheap so only Rule 2 can fire.
project_input(total) := {"projects": [{
  "name": "lab-project",
  "monthlyCost": total,
  "breakdown": {"resources": []},
}]}

# ---------------------------------------------------------------------------
# Rule 1A / 1B: per-resource limit ($80/mo, strictly greater than denies)
# ---------------------------------------------------------------------------

test_v2_resource_at_79_99_allowed if {
  infracost.allow with input as v2_input("79.99")
}

test_v2_resource_at_80_01_denied if {
  not infracost.allow with input as v2_input("80.01")
  count(infracost.deny) == 1 with input as v2_input("80.01")
}

test_v2_resource_exactly_80_allowed if {
  infracost.allow with input as v2_input("80")
}

test_breakdown_resource_at_79_99_allowed if {
  infracost.allow with input as breakdown_input("79.99")
}

test_breakdown_resource_at_80_01_denied if {
  not infracost.allow with input as breakdown_input("80.01")
  count(infracost.deny) == 1 with input as breakdown_input("80.01")
}

test_breakdown_resource_exactly_80_allowed if {
  infracost.allow with input as breakdown_input("80")
}

test_numeric_monthly_cost_above_80_denied if {
  not infracost.allow with input as v2_input(80.01)
}

test_numeric_monthly_cost_at_79_99_allowed if {
  infracost.allow with input as v2_input(79.99)
}

# ---------------------------------------------------------------------------
# Duplicate-message guard: one expensive resource => exactly one deny message
# ---------------------------------------------------------------------------

test_breakdown_expensive_resource_yields_single_deny if {
  count(infracost.deny) == 1 with input as breakdown_input_typed("120.00")
}

test_breakdown_expensive_resource_uses_ci_message if {
  some msg in infracost.deny with input as breakdown_input_typed("120.00")
  contains(msg, "(CI)")
}

test_v2_expensive_resource_yields_single_deny if {
  count(infracost.deny) == 1 with input as v2_input("120.00")
}

# ---------------------------------------------------------------------------
# Rule 2: per-project budget ($200/mo, strictly greater than denies)
# ---------------------------------------------------------------------------

test_project_at_199_99_allowed if {
  infracost.allow with input as project_input("199.99")
}

test_project_at_200_01_denied if {
  not infracost.allow with input as project_input("200.01")
  count(infracost.deny) == 1 with input as project_input("200.01")
}

test_project_exactly_200_allowed if {
  infracost.allow with input as project_input("200")
}

# ---------------------------------------------------------------------------
# Empty / compliant inputs
# ---------------------------------------------------------------------------

test_empty_input_allowed if {
  infracost.allow with input as {"projects": []}
}

# --- Soft Warning (warn) Tests ---

test_v2_resource_at_50_no_warn if {
  inp := {"projects": [{"name": "aws", "resources": [
    {"name": "aws_instance.mid", "resourceType": "aws_instance", "monthlyCost": "50.00"},
  ]}]}
  count(infracost.warn) == 0 with input as inp
  infracost.allow with input as inp
}

test_v2_resource_at_65_warns_but_allows if {
  inp := {"projects": [{"name": "aws", "resources": [
    {"name": "aws_instance.mid", "resourceType": "aws_instance", "monthlyCost": "65.00"},
  ]}]}
  count(infracost.warn) == 1 with input as inp
  infracost.allow with input as inp
}

test_breakdown_resource_at_65_single_warn if {
  inp := {"projects": [{"name": "azure", "breakdown": {"resources": [
    {"name": "azurerm_virtual_machine.mid", "resourceType": "azurerm_virtual_machine", "monthlyCost": "65.00"},
  ]}}]}
  count(infracost.warn) == 1 with input as inp
  infracost.allow with input as inp
}

test_resource_above_80_denies_without_duplicate_warn if {
  inp := {"projects": [{"name": "aws", "resources": [
    {"name": "aws_instance.big", "resourceType": "aws_instance", "monthlyCost": "85.00"},
  ]}]}
  count(infracost.deny) == 1 with input as inp
  count(infracost.warn) == 0 with input as inp
}

test_project_at_160_no_warn if {
  inp := {"projects": [{"name": "gcp", "monthlyCost": "160.00"}]}
  count(infracost.warn) == 0 with input as inp
  infracost.allow with input as inp
}

test_project_at_180_warns_but_allows if {
  inp := {"projects": [{"name": "gcp", "monthlyCost": "180.00"}]}
  count(infracost.warn) == 1 with input as inp
  infracost.allow with input as inp
}

test_project_exactly_200_warns_but_allows if {
  inp := {"projects": [{"name": "gcp", "monthlyCost": "200.00"}]}
  count(infracost.warn) == 1 with input as inp
  infracost.allow with input as inp
}

test_project_at_200_01_denies_without_warn if {
  inp := {"projects": [{"name": "gcp", "monthlyCost": "200.01"}]}
  count(infracost.deny) == 1 with input as inp
  count(infracost.warn) == 0 with input as inp
}

# ---------------------------------------------------------------------------
# P5.2 fail-closed input contract
# ---------------------------------------------------------------------------

test_empty_input_not_allowed if {
  not infracost.allow with input as {}
}

test_empty_input_denied_with_reason if {
  count(infracost.deny) == 1 with input as {}
}

test_non_array_projects_not_allowed if {
  not infracost.allow with input as {"projects": "x"}
}
