package infracost.ai_k8s_test

import rego.v1

import data.infracost.ai_k8s

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

good_tags := {"ProductDomain": "checkout", "CostCenter": "CC-5100"}

# One project holding a single resource.
single(rtype, cost, tags) := {"projects": [{
	"name": "ai-k8s",
	"breakdown": {"resources": [{
		"name": "res.main",
		"resourceType": rtype,
		"monthlyCost": cost,
		"tags": tags,
	}]},
}]}

with_labels(rtype, cost, labels) := {"projects": [{
	"name": "ai-k8s",
	"breakdown": {"resources": [{
		"name": "res.main",
		"resourceType": rtype,
		"monthlyCost": cost,
		"labels": labels,
	}]},
}]}

# ---------------------------------------------------------------------------
# Rule 1: mandatory ProductDomain / CostCenter
# ---------------------------------------------------------------------------

test_tagged_node_pool_under_limit_allowed if {
	ai_k8s.allow with input as single("aws_eks_node_group", "120", good_tags)
}

test_tagged_ai_deployment_under_limit_allowed if {
	ai_k8s.allow with input as single("azurerm_cognitive_deployment", "99.5", good_tags)
}

test_missing_product_domain_denied if {
	in1 := single("aws_eks_node_group", "120", {"CostCenter": "CC-5100"})
	not ai_k8s.allow with input as in1
	count(ai_k8s.deny) == 1 with input as in1
}

test_missing_cost_center_denied if {
	in1 := single("azurerm_kubernetes_cluster_node_pool", "120", {"ProductDomain": "checkout"})
	count(ai_k8s.deny) == 1 with input as in1
}

test_missing_both_tags_yields_two_violations if {
	count(ai_k8s.deny) == 2 with input as single("aws_bedrock_provisioned_model_throughput", "50", {})
}

test_untagged_resource_without_tags_field_denied if {
	in1 := {"projects": [{"name": "p", "breakdown": {"resources": [{
		"name": "res.main",
		"resourceType": "aws_eks_node_group",
		"monthlyCost": "10",
	}]}}]}
	count(ai_k8s.deny) == 2 with input as in1
}

test_empty_or_blank_tag_value_counts_as_missing if {
	in1 := single("aws_eks_node_group", "120", {"ProductDomain": "  ", "CostCenter": ""})
	count(ai_k8s.deny) == 2 with input as in1
}

test_gcp_snake_case_labels_accepted if {
	in1 := with_labels(
		"google_container_node_pool", "120",
		{"product_domain": "search-ai", "cost_center": "CC-5200"},
	)
	ai_k8s.allow with input as in1
}

test_out_of_scope_resource_is_ignored if {
	ai_k8s.allow with input as single("aws_instance", "5000", {})
}

# ---------------------------------------------------------------------------
# Rule 2: $300/mo needs approved_by_finops (strictly greater than denies)
# ---------------------------------------------------------------------------

test_exactly_300_allowed_without_approval if {
	ai_k8s.allow with input as single("aws_eks_node_group", "300", good_tags)
}

test_300_01_denied_without_approval if {
	in1 := single("aws_eks_node_group", "300.01", good_tags)
	not ai_k8s.allow with input as in1
	count(ai_k8s.deny) == 1 with input as in1
}

test_provisioned_throughput_over_limit_denied if {
	count(ai_k8s.deny) == 1 with input as single("aws_bedrock_provisioned_model_throughput", "2400", good_tags)
}

test_gpu_node_pool_over_limit_with_approval_allowed if {
	tags := object.union(good_tags, {"approved_by_finops": "jane.doe"})
	ai_k8s.allow with input as single("google_container_node_pool", "1800", tags)
}

test_blank_approval_tag_does_not_count if {
	tags := object.union(good_tags, {"approved_by_finops": ""})
	not ai_k8s.allow with input as single("aws_eks_node_group", "500", tags)
}

test_untagged_and_over_limit_gives_three_violations if {
	count(ai_k8s.deny) == 3 with input as single("aws_sagemaker_endpoint", "900", {})
}

test_cost_accepted_as_number if {
	not ai_k8s.allow with input as single("aws_eks_node_group", 450, good_tags)
}

test_snake_case_monthly_cost_supported if {
	in1 := {"projects": [{"name": "p", "breakdown": {"resources": [{
		"name": "res.main",
		"resource_type": "aws_eks_node_group",
		"monthly_cost": "450",
		"tags": good_tags,
	}]}}]}
	not ai_k8s.allow with input as in1
}

# ---------------------------------------------------------------------------
# Rule 3: soft warning band ($240 < cost <= $300) while unapproved
# ---------------------------------------------------------------------------

test_cost_in_warn_band_warns_but_allows if {
	in1 := single("aws_eks_node_group", "250", good_tags)
	ai_k8s.allow with input as in1
	count(ai_k8s.warn) == 1 with input as in1
}

test_exactly_240_does_not_warn if {
	count(ai_k8s.warn) == 0 with input as single("aws_eks_node_group", "240", good_tags)
}

test_exactly_300_warns if {
	count(ai_k8s.warn) == 1 with input as single("aws_eks_node_group", "300", good_tags)
}

test_approved_resource_does_not_warn if {
	tags := object.union(good_tags, {"approved_by_finops": "jane.doe"})
	count(ai_k8s.warn) == 0 with input as single("aws_eks_node_group", "280", tags)
}

# ---------------------------------------------------------------------------
# Multiple resources / projects, empty input
# ---------------------------------------------------------------------------

test_only_the_offending_resource_is_reported if {
	in1 := {"projects": [{"name": "p", "breakdown": {"resources": [
		{"name": "ok.pool", "resourceType": "aws_eks_node_group", "monthlyCost": "100", "tags": good_tags},
		{"name": "bad.pool", "resourceType": "aws_eks_node_group", "monthlyCost": "100", "tags": {}},
	]}}]}
	msgs := ai_k8s.deny with input as in1
	count(msgs) == 2
	bad := {m | some m in msgs; contains(m, "bad.pool")}
	count(bad) == 2
}

test_empty_input_allowed if {
	ai_k8s.allow with input as {"projects": []}
}

# P5.2 fail-closed input contract
test_missing_input_not_allowed if {
	not ai_k8s.allow with input as {}
}

test_missing_input_denied_with_reason if {
	count(ai_k8s.deny) == 1 with input as {}
}

test_non_array_projects_not_allowed if {
	not ai_k8s.allow with input as {"projects": {}}
}
