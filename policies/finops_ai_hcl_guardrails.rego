package finops.guardrails.v2027

import rego.v1

# 1. Detect implicit gp2 EBS volumes (default HCL behavior when volume_type is omitted)
deny_implicit_gp2 contains msg if {
    some rc in input.resource_changes
    rc.type == "aws_ebs_volume"
    after := rc.change.after
    object.get(after, "type", "gp2") == "gp2"

    msg := sprintf("[FINOPS-HCL-01] Resource '%s' uses legacy 'gp2' storage (implicit HCL default). Explicitly set type = \"gp3\" for better price-performance.", [rc.address])
}

# 2. Detect implicit gp2 on EC2 root_block_device
deny_implicit_ec2_root_gp2 contains msg if {
    some rc in input.resource_changes
    rc.type == "aws_instance"
    after := rc.change.after
    root_blocks := object.get(after, "root_block_device", [])
    some block in root_blocks
    object.get(block, "volume_type", "gp2") == "gp2"

    msg := sprintf("[FINOPS-HCL-02] EC2 instance '%s' root_block_device defaults to 'gp2'. Explicitly set volume_type = \"gp3\".", [rc.address])
}

# 3. FinOps + DORA Lifecycle: Warn on previous-generation compute instances
warn_legacy_instance_generation contains msg if {
    some rc in input.resource_changes
    rc.type == "aws_instance"
    instance_type := rc.change.after.instance_type
    regex.match(`^(m[3-5]|c[4-5]|r[4-5])\.`, instance_type)

    msg := sprintf("[FINOPS-LIFECYCLE-01] Instance '%s' (%s) uses a previous-generation family. Migrate to m6i/m7i or Graviton to improve cost efficiency and operational resilience.", [rc.address, instance_type])
}

# 4. FinOps + DORA Lifecycle: Warn on legacy RDS PostgreSQL versions exposed to Extended Support fees
warn_rds_extended_support contains msg if {
    some rc in input.resource_changes
    rc.type == "aws_db_instance"
    after := rc.change.after
    object.get(after, "engine", "") == "postgres"
    version := object.get(after, "engine_version", "")
    regex.match(`^(11|12|13)\.`, version)

    msg := sprintf("[FINOPS-LIFECYCLE-02] RDS instance '%s' runs PostgreSQL %s, which incurs AWS Extended Support surcharges and violates DORA currency baselines. Upgrade to PostgreSQL 16+.", [rc.address, version])
}

# 5. FinOps for AI: Enforce Prompt Caching & budget tier tags on Bedrock / Azure OpenAI deployments
deny_ai_without_guardrails contains msg if {
    some rc in input.resource_changes
    rc.type in ["aws_bedrock_guardrail", "aws_bedrockagent_agent", "azurerm_cognitive_deployment"]

    tags := object.get(rc.change.after, "tags", {})
    not object.get(tags, "ai-caching-enabled", false)
    not object.get(tags, "ai-budget-tier", false)

    msg := sprintf("[FINOPS-AI-01] AI resource '%s' is missing required 'ai-budget-tier' and 'ai-caching-enabled' tags to prevent unthrottled Input/Reasoning token spend.", [rc.address])
}
