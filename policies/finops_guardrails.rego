package infracost

import rego.v1

get_cost(res) := to_number(res.monthlyCost) if {
  res.monthlyCost
} else := to_number(res.monthly_cost) if {
  res.monthly_cost
}

# Rule 1A: $80/month limit per single resource (Infracost CLI v2 format - local)
deny contains msg if {
  walk(input, [_, res])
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

# Rule 1B: $80/month limit per single resource (Infracost CLI v0.10.x format - GitHub Actions)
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

# Rule 2: $150/month budget limit per project
deny contains msg if {
  some project in input.projects
  cost := get_cost(project)
  cost > 150
  msg := sprintf(
    "FINOPS PROJECT BUDGET: Project '%s' costs $%v/mo (limit: $150/mo).",
    [project.name, cost]
  )
}

# Rule 3: Logical gate for CI/CD (returns true only when 0 violations exist)
allow if {
  count(deny) == 0
}
