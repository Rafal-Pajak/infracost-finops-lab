package infracost.ai_k8s

import rego.v1

# AI/LLM and shared Kubernetes guardrails.
#
# Input: Infracost JSON breakdown (projects[].breakdown.resources[]), the same format that
# Rule 1B in finops_guardrails.rego reads in CI. Tags are read from `tags` (AWS / Azure) or
# `labels` (GCP). Infracost only reports tags it can see in the Terraform code.

# Resource types in scope: AI/LLM capacity and Kubernetes node pools.
ai_types := {
	"aws_bedrock_provisioned_model_throughput",
	"aws_sagemaker_endpoint",
	"azurerm_cognitive_deployment",
	"google_vertex_ai_endpoint",
}

k8s_types := {
	"aws_eks_node_group",
	"azurerm_kubernetes_cluster_node_pool",
	"google_container_node_pool",
}

in_scope_types := ai_types | k8s_types

# Monthly cost above this needs an `approved_by_finops` tag.
approval_threshold := 300

# Soft warning starts at 80% of the threshold.
warn_threshold := 240

required_tags := {"ProductDomain", "CostCenter"}

# Accepted spellings per tag, so GCP snake_case labels satisfy the same rule.
tag_aliases := {
	"ProductDomain": ["ProductDomain", "product_domain"],
	"CostCenter": ["CostCenter", "cost_center"],
	"approved_by_finops": ["approved_by_finops"],
}

get_cost(res) := to_number(res.monthlyCost) if {
	res.monthlyCost
} else := to_number(res.monthly_cost) if {
	res.monthly_cost
}

resource_type(res) := res.resourceType if {
	res.resourceType
} else := res.resource_type if {
	res.resource_type
}

# Every in-scope resource in every project.
in_scope contains [project, res] if {
	some project in input.projects
	some res in project.breakdown.resources
	resource_type(res) in in_scope_types
}

# A tag counts only when it is set to a non-empty string, in `tags` or in `labels`.
has_tag(res, key) if {
	some alias in tag_aliases[key]
	is_string(res.tags[alias])
	trim_space(res.tags[alias]) != ""
}

has_tag(res, key) if {
	some alias in tag_aliases[key]
	is_string(res.labels[alias])
	trim_space(res.labels[alias]) != ""
}

# Rule 1: mandatory ProductDomain / CostCenter on AI and Kubernetes node pool resources
deny contains msg if {
	some [project, res] in in_scope
	some tag in required_tags
	not has_tag(res, tag)
	msg := sprintf(
		"AI/K8S GUARDRAIL: Resource '%s' (%s) in project '%s' is missing the mandatory '%s' tag/label.",
		[res.name, resource_type(res), project.name, tag],
	)
}

# Rule 2: AI throughput or node pool above $300/mo needs an explicit approved_by_finops tag
deny contains msg if {
	some [project, res] in in_scope
	cost := get_cost(res)
	cost > approval_threshold
	not has_tag(res, "approved_by_finops")
	msg := sprintf(
		"AI/K8S BUDGET: Resource '%s' (%s) in project '%s' costs $%v/mo, above the $%v/mo limit, and has no 'approved_by_finops' tag.",
		[res.name, resource_type(res), project.name, cost, approval_threshold],
	)
}

# Rule 3: soft warning ($240 < cost <= $300) while still unapproved
warn contains msg if {
	some [project, res] in in_scope
	cost := get_cost(res)
	cost > warn_threshold
	cost <= approval_threshold
	not has_tag(res, "approved_by_finops")
	msg := sprintf(
		"AI/K8S WARNING: Resource '%s' (%s) in project '%s' costs $%v/mo, approaching the $%v/mo approval threshold.",
		[res.name, resource_type(res), project.name, cost, approval_threshold],
	)
}

# Fail-closed input contract: an Infracost breakdown must carry a `projects` array.
# Empty/missing input ({}) is a contract error, never an implicit ALLOW.
required_input_valid if {
	is_array(input.projects)
}

deny contains msg if {
	not required_input_valid
	msg := "AI/K8S GUARDRAIL: Input is empty or malformed (requires an Infracost breakdown with a 'projects' array); failing closed."
}

# Rule 4: logical gate for CI/CD (true only when there are 0 deny violations)
allow if {
	required_input_valid
	count(deny) == 0
}
