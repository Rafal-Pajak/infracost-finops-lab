package infracost

import rego.v1

get_cost(res) := to_number(res.monthlyCost) if {
  res.monthlyCost
} else := to_number(res.monthly_cost) if {
  res.monthly_cost
}

# Breakdown resources (projects[i].breakdown.resources[j]) are owned by Rule 1B / 4B.
# Rule 1A / 4A must skip them, otherwise a single resource yields two messages.
is_breakdown_resource_path(path) if {
  path[0] == "projects"
  path[2] == "breakdown"
  path[3] == "resources"
}

# Rule 1A: $80/month hard limit per single resource (Infracost CLI v2 format - local)
deny contains msg if {
  walk(input, [path, res])
  not is_breakdown_resource_path(path)
  not input.projects[path[1]].breakdown
  is_object(res)
  res.resourceType
  res.name
  cost := get_cost(res)
  cost > 80
  msg := sprintf(
    "FINOPS GUARDRAIL: Resource '%s' (%s) costs $%v/mo, exceeding the $80/mo limit.",
    [res.name, res.resourceType, cost]
  )
}

# Rule 1B: $80/month hard limit per single resource (Infracost CLI v0.10.x format - GitHub Actions)
deny contains msg if {
  some project in input.projects
  some res in project.breakdown.resources
  cost := get_cost(res)
  cost > 80
  msg := sprintf(
    "FINOPS GUARDRAIL (CI): Resource '%s' in project '%s' costs $%v/mo, exceeding the $80/mo limit.",
    [res.name, project.name, cost]
  )
}

# Rule 2: $200/month hard budget limit per project
deny contains msg if {
  some project in input.projects
  cost := get_cost(project)
  cost > 200
  msg := sprintf(
    "FINOPS PROJECT BUDGET: Project '%s' costs $%v/mo (limit: $200/mo).",
    [project.name, cost]
  )
}

# Fail-closed input contract: an Infracost breakdown must carry a `projects` array
# (CLI breakdown) or a `resources` array (CLI v2 flat format).
# Empty/missing input ({}) is a contract error, never an implicit ALLOW.
required_input_valid if {
  is_array(input.projects)
}

required_input_valid if {
  is_array(input.resources)
}

deny contains msg if {
  not required_input_valid
  msg := "FINOPS GUARDRAIL: Input is empty or malformed (requires an Infracost breakdown with a 'projects' or 'resources' array); failing closed."
}

# Rule 3: Logical gate for CI/CD (returns true only when 0 deny violations exist)
allow if {
  required_input_valid
  count(deny) == 0
}

# Rule 4A: Soft warning ($50 < cost <= $80) per single resource (Infracost CLI v2 format)
warn contains msg if {
  walk(input, [path, res])
  not is_breakdown_resource_path(path)
  not input.projects[path[1]].breakdown
  is_object(res)
  res.resourceType
  res.name
  cost := get_cost(res)
  cost > 50
  cost <= 80
  msg := sprintf(
    "FINOPS WARNING: Resource '%s' (%s) costs $%v/mo, approaching the $80/mo limit.",
    [res.name, res.resourceType, cost]
  )
}

# Rule 4B: Soft warning ($50 < cost <= $80) per single resource (Infracost CLI breakdown format)
warn contains msg if {
  some project in input.projects
  some res in project.breakdown.resources
  cost := get_cost(res)
  cost > 50
  cost <= 80
  msg := sprintf(
    "FINOPS WARNING (CI): Resource '%s' in project '%s' costs $%v/mo, approaching the $80/mo limit.",
    [res.name, project.name, cost]
  )
}

# Rule 5: Soft warning ($160 < cost <= $200, i.e. 80% of the project budget) per project
warn contains msg if {
  some project in input.projects
  cost := get_cost(project)
  cost > 160
  cost <= 200
  msg := sprintf(
    "FINOPS PROJECT WARNING: Project '%s' costs $%v/mo, approaching the $200/mo budget.",
    [project.name, cost]
  )
}
