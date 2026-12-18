package governance.exceptions

import rego.v1

# Scoped, expiring policy exceptions (P5.3).
#
# An exception waives exactly one violation: same policy_id + resource + environment. It never
# disables input validation, environment-scope checks or evaluation completeness.
#
# Input (assembled by the caller; this module reads no files):
#   now                  RFC 3339 UTC instant used as the clock (never time.now_ns, so decisions replay)
#   evaluation_complete  must be literally true, otherwise the module answers ERROR
#   violations           [{policy_id, resource, environment, message?, category?}] - the original DENYs
#   registry             governance/exceptions.json (PolicyExceptions/v1)
#   catalog              governance/control-catalog.json (ControlCatalog/v1)
#   approvers            list of identities from a source INDEPENDENT of the registry (e.g. an org team
#                        export or base-branch CODEOWNERS). approved_by must be listed there and must
#                        differ from owner; otherwise the exception has no effect.
#
# Output: status (ERROR > DENY > WARN > ALLOW), errors, deny, warn, annotations, allow.
#   ERROR - evaluation incomplete, bad clock, or a malformed registry/catalog/approvers/violations.
#           No exception is applied while errors exist, so known violations stay in `deny`.
#   DENY  - a violation without an active, approved, exactly scoped exception.
#   WARN  - only excepted violations whose exception expires in < 14 days (date and owner reported).
#   ALLOW - complete evaluation, every violation covered (annotated in `annotations`).

required_fields := ["exception_id", "policy_id", "resource", "environment", "owner", "approved_by", "expires_at", "justification", "ticket"]

valid_environments := {"dev", "test", "staging", "nonprod", "prod"}

# Violations in these categories can never be waived, whatever the registry says.
non_waivable_categories := {"input_validation", "environment_scope", "evaluation_completeness"}

warn_window_ns := ((14 * 24) * 60) * 60 * 1000000000

_rfc3339_utc := `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$`

parse_ts(s) := ns if {
	is_string(s)
	regex.match(_rfc3339_utc, s)
	ns := time.parse_rfc3339_ns(s)
}

nonempty_string(x) if {
	is_string(x)
	trim_space(x) != ""
}

# ---- normalised inputs (malformed shapes become empty here and are reported in `errors`) ----

exceptions := input.registry.exceptions if is_array(input.registry.exceptions) else := []

violations := input.violations if is_array(input.violations) else := []

controls := input.catalog.controls if is_array(input.catalog.controls) else := []

approvers := {a | some a in input.approvers; nonempty_string(a)} if is_array(input.approvers) else := set()

catalog_by_id := {c.policy_id: c | some c in controls; is_object(c); nonempty_string(c.policy_id)}

# ---- contract errors ----

errors contains "evaluation is incomplete: evaluation_complete must be true; exceptions cannot waive completeness" if {
	object.get(input, "evaluation_complete", false) != true
}

errors contains "clock 'now' is missing or not an RFC 3339 UTC timestamp" if {
	not parse_ts(object.get(input, "now", null))
}

errors contains "registry must be an object with schema PolicyExceptions/v1 and an 'exceptions' array" if {
	not registry_shape_ok
}

registry_shape_ok if {
	is_object(input.registry)
	input.registry.schema == "PolicyExceptions/v1"
	is_array(input.registry.exceptions)
}

errors contains "catalog must be an object with schema ControlCatalog/v1 and a 'controls' array" if {
	not catalog_shape_ok
}

catalog_shape_ok if {
	is_object(input.catalog)
	input.catalog.schema == "ControlCatalog/v1"
	is_array(input.catalog.controls)
}

errors contains "approvers must be an array of non-empty strings from an independent source" if {
	not approvers_shape_ok
}

approvers_shape_ok if {
	is_array(input.approvers)
	every a in input.approvers {
		nonempty_string(a)
	}
}

errors contains "violations must be an array" if {
	not is_array(input.violations)
}

errors contains sprintf("violation[%d] needs non-empty string policy_id, resource and environment", [i]) if {
	some i, v in violations
	not violation_ok(v)
}

violation_ok(v) if {
	is_object(v)
	nonempty_string(v.policy_id)
	nonempty_string(v.resource)
	nonempty_string(v.environment)
}

errors contains sprintf("catalog control[%d] needs a non-empty string policy_id", [i]) if {
	some i, c in controls
	not is_object(c)
}

errors contains sprintf("catalog control[%d] needs a non-empty string policy_id", [i]) if {
	some i, c in controls
	is_object(c)
	not nonempty_string(c.policy_id)
}

errors contains sprintf("exception[%d] must be an object", [i]) if {
	some i, e in exceptions
	not is_object(e)
}

errors contains sprintf("exception[%d] field '%s' is missing or not a non-empty string", [i, f]) if {
	some i, e in exceptions
	is_object(e)
	some f in required_fields
	not nonempty_string(object.get(e, f, null))
}

errors contains sprintf("exception[%d] scope field '%s' must be exact (no wildcards)", [i, f]) if {
	some i, e in exceptions
	is_object(e)
	some f in ["policy_id", "resource", "environment"]
	is_string(e[f])
	regex.match(`[*?]`, e[f])
}

errors contains sprintf("exception[%d] environment '%s' is not one of the recognised environments", [i, e.environment]) if {
	some i, e in exceptions
	is_object(e)
	nonempty_string(e.environment)
	not e.environment in valid_environments
}

errors contains sprintf("exception[%d] expires_at is not an RFC 3339 UTC timestamp", [i]) if {
	some i, e in exceptions
	is_object(e)
	nonempty_string(e.expires_at)
	not parse_ts(e.expires_at)
}

errors contains sprintf("exception[%d] policy_id '%s' is not in the control catalog", [i, e.policy_id]) if {
	some i, e in exceptions
	is_object(e)
	nonempty_string(e.policy_id)
	not catalog_by_id[e.policy_id]
}

errors contains sprintf("exception[%d] policy_id '%s' is not waivable", [i, e.policy_id]) if {
	some i, e in exceptions
	is_object(e)
	nonempty_string(e.policy_id)
	catalog_by_id[e.policy_id].waivable == false
}

errors contains sprintf("exception_id '%s' is duplicated", [e.exception_id]) if {
	some i, e in exceptions
	some j, other in exceptions
	i < j
	is_object(e)
	is_object(other)
	e.exception_id == other.exception_id
}

# ---- exception matching (only when the whole input is valid) ----

now_ns := parse_ts(input.now)

approved(e) if {
	e.approved_by in approvers
	e.approved_by != e.owner # no self-approval
}

active(e) if {
	parse_ts(e.expires_at) > now_ns # exactly at expires_at the exception is already void
}

scope_matches(v, e) if {
	v.policy_id == e.policy_id
	v.resource == e.resource
	v.environment == e.environment
}

waivable_violation(v) if {
	not object.get(v, "category", "") in non_waivable_categories
	catalog_by_id[v.policy_id].waivable == true
}

applied contains [k, i] if {
	count(errors) == 0
	some k, v in violations
	some i, e in exceptions
	waivable_violation(v)
	scope_matches(v, e)
	approved(e)
	active(e)
}

excepted := {k | some [k, _] in applied}

describe(v) := sprintf("[%s] %s (%s, %s)", [v.policy_id, object.get(v, "message", "policy violation"), v.resource, v.environment])

deny contains msg if {
	some k, v in violations
	is_object(v)
	not k in excepted
	msg := describe_safe(v)
}

describe_safe(v) := describe(v) if violation_ok(v)

else := sprintf("[%s] malformed violation", [object.get(v, "policy_id", "unknown")])

warn contains msg if {
	some [k, i] in applied
	e := exceptions[i]
	expiry := parse_ts(e.expires_at)
	expiry - now_ns < warn_window_ns
	msg := sprintf("EXCEPTION EXPIRING: %s waives %s on %s (%s) until %s; owner: %s", [e.exception_id, e.policy_id, e.resource, e.environment, e.expires_at, e.owner])
}

annotations contains a if {
	some [k, i] in applied
	e := exceptions[i]
	a := object.filter(e, ["exception_id", "policy_id", "resource", "environment", "owner", "approved_by", "expires_at", "ticket"])
}

default status := "ERROR"

status := "ERROR" if count(errors) > 0

else := "DENY" if count(deny) > 0

else := "WARN" if count(warn) > 0

else := "ALLOW"

allow if {
	count(errors) == 0
	count(deny) == 0
}
