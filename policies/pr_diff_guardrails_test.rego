package infracost.pr_diff_test

import data.infracost.pr_diff
import rego.v1

test_zero_delta_allowed_without_warnings if {
	pr_diff.allow with input as {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 100.0,
		"delta_monthly": 0.0,
		"approved_delta": false,
		"incomplete_resources": 0,
	}
	count(pr_diff.warn) == 0 with input as {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 100.0,
		"delta_monthly": 0.0,
		"approved_delta": false,
		"incomplete_resources": 0,
	}
}

test_cost_reduction_negative_delta_allowed if {
	p := {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 65.0,
		"delta_monthly": -35.0,
		"approved_delta": false,
		"incomplete_resources": 0,
	}
	pr_diff.allow with input as p
	count(pr_diff.warn) == 0 with input as p
}

test_exactly_20_delta_has_no_warning if {
	p := {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 120.0,
		"delta_monthly": 20.0,
		"approved_delta": false,
		"incomplete_resources": 0,
	}
	pr_diff.allow with input as p
	count(pr_diff.warn) == 0 with input as p
}

test_delta_35_warns_but_allows if {
	p := {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 135.0,
		"delta_monthly": 35.0,
		"approved_delta": false,
		"incomplete_resources": 0,
	}
	pr_diff.allow with input as p
	count(pr_diff.warn) == 1 with input as p
}

test_exactly_50_delta_warns_but_allows if {
	p := {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 150.0,
		"delta_monthly": 50.0,
		"approved_delta": false,
		"incomplete_resources": 0,
	}
	pr_diff.allow with input as p
	count(pr_diff.warn) == 1 with input as p
}

test_delta_above_50_denied_when_unapproved if {
	p := {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 150.01,
		"delta_monthly": 50.01,
		"approved_delta": false,
		"incomplete_resources": 0,
	}
	not pr_diff.allow with input as p
	count(pr_diff.deny) == 1 with input as p
}

test_delta_above_50_allowed_when_explicitly_approved if {
	p := {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 250.0,
		"delta_monthly": 150.0,
		"approved_delta": true,
		"incomplete_resources": 0,
	}
	pr_diff.allow with input as p
	count(pr_diff.deny) == 0 with input as p
	count(pr_diff.warn) == 0 with input as p
}

test_mixed_or_non_usd_currency_denied if {
	p := {
		"currency": "MIXED",
		"baseline_monthly": 100.0,
		"proposed_monthly": 100.0,
		"delta_monthly": 0.0,
		"approved_delta": false,
		"incomplete_resources": 0,
	}
	not pr_diff.allow with input as p
	count(pr_diff.deny) == 1 with input as p
}

test_incomplete_resources_denied if {
	p := {
		"currency": "USD",
		"baseline_monthly": 100.0,
		"proposed_monthly": 100.0,
		"delta_monthly": 0.0,
		"approved_delta": false,
		"incomplete_resources": 2,
	}
	not pr_diff.allow with input as p
	count(pr_diff.deny) == 1 with input as p
}

test_multiple_violations_reported_together if {
	p := {
		"currency": "EUR",
		"baseline_monthly": 100.0,
		"proposed_monthly": 100.0,
		"delta_monthly": 0.0,
		"approved_delta": false,
		"incomplete_resources": 1,
	}
	not pr_diff.allow with input as p
	count(pr_diff.deny) == 2 with input as p
}
