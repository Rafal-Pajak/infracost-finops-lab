package governance.exceptions_test

import rego.v1

import data.governance.exceptions as exc

# Fixed UTC clocks. The fixture exception expires at 2027-03-31T23:59:59Z.
before_window := "2027-03-01T00:00:00Z" # 30+ days left
exactly_14d := "2027-03-17T23:59:59Z" # exactly 14 days left: not yet < 14 days
inside_window := "2027-03-20T00:00:00Z" # ~11.9 days left
one_second_left := "2027-03-31T23:59:58Z"
at_expiry := "2027-03-31T23:59:59Z"
after_expiry := "2027-04-01T00:00:00Z"

catalog := {"schema": "ControlCatalog/v1", "controls": [
	{"policy_id": "FINOPS-HCL-01", "waivable": true},
	{"policy_id": "FINOPS-HCL-02", "waivable": true},
	{"policy_id": "FINOPS-AI-01", "waivable": false},
]}

good_exception := {
	"exception_id": "EXC-2026-001",
	"policy_id": "FINOPS-HCL-01",
	"resource": "aws_ebs_volume.legacy_data",
	"environment": "prod",
	"owner": "application-team",
	"approved_by": "finops-approver",
	"expires_at": "2027-03-31T23:59:59Z",
	"justification": "Temporary migration dependency",
	"ticket": "CHG-12345",
}

violation := {
	"policy_id": "FINOPS-HCL-01",
	"resource": "aws_ebs_volume.legacy_data",
	"environment": "prod",
	"message": "uses gp2",
}

mk(now, vs, excs) := {
	"now": now,
	"evaluation_complete": true,
	"violations": vs,
	"registry": {"schema": "PolicyExceptions/v1", "exceptions": excs},
	"catalog": catalog,
	"approvers": ["finops-approver", "platform-lead"],
}

# ---- clock: before expiry / < 14 days / exactly at expiry / after expiry ----

test_before_window_allows_with_annotation if {
	inp := mk(before_window, [violation], [good_exception])
	exc.status == "ALLOW" with input as inp
	exc.allow with input as inp
	count(exc.warn) == 0 with input as inp
	count(exc.deny) == 0 with input as inp
	some a in exc.annotations with input as inp
	a.exception_id == "EXC-2026-001"
}

test_exactly_14_days_left_is_not_yet_warning if {
	exc.status == "ALLOW" with input as mk(exactly_14d, [violation], [good_exception])
}

test_inside_14_day_window_warns_with_date_and_owner if {
	inp := mk(inside_window, [violation], [good_exception])
	exc.status == "WARN" with input as inp
	exc.allow with input as inp
	some msg in exc.warn with input as inp
	contains(msg, "2027-03-31T23:59:59Z")
	contains(msg, "application-team")
	contains(msg, "EXC-2026-001")
}

test_one_second_before_expiry_still_active_and_warns if {
	exc.status == "WARN" with input as mk(one_second_left, [violation], [good_exception])
}

test_exactly_at_expiry_is_expired_and_denies if {
	inp := mk(at_expiry, [violation], [good_exception])
	exc.status == "DENY" with input as inp
	not exc.allow with input as inp
	count(exc.deny) == 1 with input as inp
}

test_after_expiry_denies_original_violation if {
	inp := mk(after_expiry, [violation], [good_exception])
	exc.status == "DENY" with input as inp
	some msg in exc.deny with input as inp
	contains(msg, "FINOPS-HCL-01")
	contains(msg, "aws_ebs_volume.legacy_data")
}

# ---- approval ----

test_unlisted_approver_does_not_count if {
	e := object.union(good_exception, {"approved_by": "someone-else"})
	exc.status == "DENY" with input as mk(before_window, [violation], [e])
}

test_self_approval_is_rejected_even_if_listed if {
	e := object.union(good_exception, {"owner": "finops-approver"})
	exc.status == "DENY" with input as mk(before_window, [violation], [e])
}

test_empty_approver_source_means_no_exception if {
	inp := object.union(mk(before_window, [violation], [good_exception]), {"approvers": []})
	exc.status == "DENY" with input as inp
}

test_missing_approver_source_is_error if {
	inp := object.remove(mk(before_window, [violation], [good_exception]), ["approvers"])
	exc.status == "ERROR" with input as inp
	not exc.allow with input as inp
}

# ---- scope: policy_id + resource + environment, nothing broader ----

test_other_resource_stays_denied if {
	v := object.union(violation, {"resource": "aws_ebs_volume.other"})
	exc.status == "DENY" with input as mk(before_window, [v], [good_exception])
}

test_other_policy_stays_denied if {
	v := object.union(violation, {"policy_id": "FINOPS-HCL-02"})
	exc.status == "DENY" with input as mk(before_window, [v], [good_exception])
}

test_prod_exception_does_not_cover_dev if {
	v := object.union(violation, {"environment": "dev"})
	exc.status == "DENY" with input as mk(before_window, [v], [good_exception])
}

test_unrelated_violation_still_denies_next_to_excepted_one if {
	other := object.union(violation, {"resource": "aws_ebs_volume.other"})
	inp := mk(before_window, [violation, other], [good_exception])
	exc.status == "DENY" with input as inp
	count(exc.deny) == 1 with input as inp
	count(exc.annotations) == 1 with input as inp
}

# ---- never bypass validation / environment scope / completeness ----

test_non_waivable_category_is_never_excepted if {
	v := object.union(violation, {"category": "input_validation"})
	exc.status == "DENY" with input as mk(before_window, [v], [good_exception])
	v2 := object.union(violation, {"category": "environment_scope"})
	exc.status == "DENY" with input as mk(before_window, [v2], [good_exception])
	v3 := object.union(violation, {"category": "evaluation_completeness"})
	exc.status == "DENY" with input as mk(before_window, [v3], [good_exception])
}

test_exception_for_non_waivable_policy_is_registry_error if {
	e := object.union(good_exception, {"policy_id": "FINOPS-AI-01"})
	v := object.union(violation, {"policy_id": "FINOPS-AI-01"})
	inp := mk(before_window, [v], [e])
	exc.status == "ERROR" with input as inp
	count(exc.deny) == 1 with input as inp # the original violation is not hidden by the error
}

test_incomplete_evaluation_is_error_not_allow if {
	inp := object.union(mk(before_window, [], []), {"evaluation_complete": false})
	exc.status == "ERROR" with input as inp
	not exc.allow with input as inp
}

test_missing_completeness_flag_is_error if {
	inp := object.remove(mk(before_window, [], []), ["evaluation_complete"])
	exc.status == "ERROR" with input as inp
}

test_exception_cannot_rescue_incomplete_evaluation if {
	inp := object.union(mk(before_window, [violation], [good_exception]), {"evaluation_complete": false})
	exc.status == "ERROR" with input as inp
	count(exc.deny) == 1 with input as inp
	count(exc.annotations) == 0 with input as inp
}

test_empty_input_is_error if {
	exc.status == "ERROR" with input as {}
	not exc.allow with input as {}
}

test_malformed_violation_is_error if {
	inp := mk(before_window, [{"policy_id": "FINOPS-HCL-01"}], [good_exception])
	exc.status == "ERROR" with input as inp
}

# ---- malformed registry => ERROR ----

test_malformed_registries_are_errors if {
	bad_registries := [
		"not-an-object",
		{"schema": "wrong", "exceptions": []},
		{"schema": "PolicyExceptions/v1"},
		{"schema": "PolicyExceptions/v1", "exceptions": "x"},
		{"schema": "PolicyExceptions/v1", "exceptions": ["x"]},
		{"schema": "PolicyExceptions/v1", "exceptions": [object.remove(good_exception, ["ticket"])]},
		{"schema": "PolicyExceptions/v1", "exceptions": [object.union(good_exception, {"approved_by": ""})]},
		{"schema": "PolicyExceptions/v1", "exceptions": [object.union(good_exception, {"expires_at": "tomorrow"})]},
		{"schema": "PolicyExceptions/v1", "exceptions": [object.union(good_exception, {"expires_at": "2027-03-31T23:59:59+02:00"})]},
		{"schema": "PolicyExceptions/v1", "exceptions": [object.union(good_exception, {"resource": "aws_ebs_volume.*"})]},
		{"schema": "PolicyExceptions/v1", "exceptions": [object.union(good_exception, {"environment": "*"})]},
		{"schema": "PolicyExceptions/v1", "exceptions": [object.union(good_exception, {"environment": "production"})]},
		{"schema": "PolicyExceptions/v1", "exceptions": [object.union(good_exception, {"policy_id": "UNKNOWN-01"})]},
		{"schema": "PolicyExceptions/v1", "exceptions": [good_exception, good_exception]},
	]
	every reg in bad_registries {
		inp := object.union(object.remove(mk(before_window, [violation], []), ["registry"]), {"registry": reg}) # replace, not deep-merge
		exc.status == "ERROR" with input as inp
		not exc.allow with input as inp
		count(exc.deny) == 1 with input as inp
	}
}

test_missing_registry_and_catalog_are_errors if {
	base := mk(before_window, [violation], [good_exception])
	exc.status == "ERROR" with input as object.remove(base, ["registry"])
	exc.status == "ERROR" with input as object.remove(base, ["catalog"])
}

test_bad_clock_is_error if {
	every bad in ["", "yesterday", "2027-03-01T00:00:00+01:00", "2027-03-01"] {
		exc.status == "ERROR" with input as mk(bad, [violation], [good_exception])
	}
	exc.status == "ERROR" with input as object.remove(mk(before_window, [violation], [good_exception]), ["now"])
}

# ---- baseline ----

test_no_violations_valid_registry_allows if {
	exc.status == "ALLOW" with input as mk(before_window, [], [good_exception])
}

test_no_exception_means_original_deny if {
	exc.status == "DENY" with input as mk(before_window, [violation], [])
}
