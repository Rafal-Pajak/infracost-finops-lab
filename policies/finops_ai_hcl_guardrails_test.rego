package finops.guardrails.v2027_test

import data.finops.guardrails.v2027
import rego.v1

test_deny_implicit_gp2_ebs if {
    mock_plan := {"resource_changes": [{
        "address": "aws_ebs_volume.data",
        "type": "aws_ebs_volume",
        "change": {"after": {"size": 100}},
    }]}
    count(v2027.deny_implicit_gp2) == 1 with input as mock_plan
}

test_allow_explicit_gp3_ebs if {
    mock_plan := {"resource_changes": [{
        "address": "aws_ebs_volume.data",
        "type": "aws_ebs_volume",
        "change": {"after": {"size": 100, "type": "gp3"}},
    }]}
    count(v2027.deny_implicit_gp2) == 0 with input as mock_plan
}

test_warn_legacy_ec2_generation if {
    mock_plan := {"resource_changes": [{
        "address": "aws_instance.legacy_app",
        "type": "aws_instance",
        "change": {"after": {"instance_type": "m5.2xlarge"}},
    }]}
    count(v2027.warn_legacy_instance_generation) == 1 with input as mock_plan
}

test_warn_rds_extended_support if {
    mock_plan := {"resource_changes": [{
        "address": "aws_db_instance.core",
        "type": "aws_db_instance",
        "change": {"after": {"engine": "postgres", "engine_version": "12.17"}},
    }]}
    count(v2027.warn_rds_extended_support) == 1 with input as mock_plan
}

test_deny_ai_resource_without_tags if {
    mock_plan := {"resource_changes": [{
        "address": "azurerm_cognitive_deployment.gpt",
        "type": "azurerm_cognitive_deployment",
        "change": {"after": {"tags": {"env": "prod"}}},
    }]}
    count(v2027.deny_ai_without_guardrails) == 1 with input as mock_plan
}

test_allow_ai_resource_with_guardrail_tags if {
    mock_plan := {"resource_changes": [{
        "address": "azurerm_cognitive_deployment.gpt",
        "type": "azurerm_cognitive_deployment",
        "change": {"after": {"tags": {
            "ai-budget-tier": "standard",
            "ai-caching-enabled": "true",
        }}},
    }]}
    count(v2027.deny_ai_without_guardrails) == 0 with input as mock_plan
}
