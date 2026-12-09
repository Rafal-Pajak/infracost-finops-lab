"""Schema-validated adapters mapping FOCUS 1.0 CSV and Infracost JSON into CostRecord."""
import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

from .models import CostRecord, SchemaValidationError, dollars_to_cents

REQUIRED_FOCUS_COLUMNS = frozenset({
    "BillingPeriodStart",
    "ProviderName",
    "ServiceName",
    "ResourceId",
    "EffectiveCost",
    "BilledCost",
})


def _first_present(row, candidates, default=""):
    for key in candidates:
        if key in row and row[key] is not None:
            return row[key].strip()
    return default


def load_focus_csv(
    csv_path,
    *,
    allocation_fields=("x_SiteID", "ProductDomain"),
    shared_ids=("", "SHARED", "SHARED-CONTROL-PLANE"),
    include_non_usage=False,
    currency="USD",
):
    """Parse a FOCUS 1.0 CSV export into validated CostRecord instances."""
    path = Path(csv_path)
    shared_upper = frozenset(s.upper() for s in shared_ids)
    records = []

    with open(path, mode="r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise SchemaValidationError(f"FOCUS CSV file is empty or missing header: {path}")
        missing_cols = sorted(REQUIRED_FOCUS_COLUMNS - set(reader.fieldnames))
        if missing_cols:
            raise SchemaValidationError(
                f"FOCUS CSV '{path.name}' missing required columns: {', '.join(missing_cols)}"
            )

        for line_no, raw in enumerate(reader, start=2):
            category = (raw.get("ChargeCategory") or "Usage").strip()
            if not include_non_usage and category != "Usage":
                continue

            period_raw = (raw.get("BillingPeriodStart") or "").strip()
            if len(period_raw) < 7 or period_raw[4] != "-":
                raise SchemaValidationError(
                    f"Invalid BillingPeriodStart '{period_raw}' at {path.name}:{line_no}"
                )
            billing_period = period_raw[:7]

            alloc_key = _first_present(raw, allocation_fields, default="")
            is_shared = alloc_key.upper() in shared_upper

            qty_raw = (raw.get("ConsumedQuantity") or "").strip()
            try:
                consumed_qty = float(qty_raw) if qty_raw else 0.0
            except ValueError as exc:
                raise SchemaValidationError(
                    f"Invalid ConsumedQuantity '{qty_raw}' at {path.name}:{line_no}"
                ) from exc

            records.append(
                CostRecord(
                    source_type="focus_csv",
                    billing_period=billing_period,
                    provider=(raw.get("ProviderName") or "").strip(),
                    service=(raw.get("ServiceName") or "").strip(),
                    resource_id=(raw.get("ResourceId") or "").strip(),
                    effective_cents=dollars_to_cents(raw.get("EffectiveCost"), "EffectiveCost"),
                    billed_cents=dollars_to_cents(raw.get("BilledCost"), "BilledCost"),
                    currency=(raw.get("BillingCurrency") or currency).strip() or currency,
                    charge_category=category,
                    allocation_key=alloc_key,
                    is_shared=is_shared,
                    cost_center=_first_present(raw, ("x_CostCenter", "CostCenter")),
                    environment=_first_present(raw, ("x_Environment", "Environment")),
                    tier=_first_present(raw, ("x_ServiceTier", "Tier")),
                    consumed_quantity=consumed_qty,
                    consumed_unit=(raw.get("ConsumedUnit") or "").strip(),
                )
            )
    return records


def _infer_provider(resource_type):
    if resource_type.startswith("aws_"):
        return "AWS"
    if resource_type.startswith("azurerm_"):
        return "Azure"
    if resource_type.startswith("google_"):
        return "GCP"
    return "Unknown"


# Resource types that legitimately have no cost; a null monthlyCost on these is not an estimation gap.
ZERO_COST_RESOURCE_TYPES = frozenset({
    "aws_vpc",
    "aws_subnet",
    "aws_security_group",
    "aws_security_group_rule",
    "aws_internet_gateway",
    "aws_route_table",
    "aws_route_table_association",
    "azurerm_resource_group",
    "azurerm_virtual_network",
    "azurerm_subnet",
    "azurerm_network_security_group",
    "google_compute_network",
    "google_compute_subnetwork",
    "google_compute_firewall",
})
ZERO_COST_RESOURCE_PREFIXES = ("aws_iam_", "azurerm_role_", "google_project_iam", "google_service_account")


@dataclass(frozen=True)
class InfracostAnalysis:
    """Parsed Infracost JSON: cost records plus completeness metadata."""

    records: list
    incomplete_resources: int
    project_count: int
    # (project, resource name) -> "complete" | "usage_unestimated" | "incomplete"
    resource_status: dict = field(default_factory=dict)

STATUS_COMPLETE = "complete"
STATUS_USAGE = "usage_unestimated"
STATUS_INCOMPLETE = "incomplete"
_STATUS_RANK = {STATUS_COMPLETE: 0, STATUS_USAGE: 1, STATUS_INCOMPLETE: 2}


def _is_zero_cost_type(res_type):
    return res_type in ZERO_COST_RESOURCE_TYPES or res_type.startswith(ZERO_COST_RESOURCE_PREFIXES)


def _is_blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _summary_count(summary, key):
    value = summary.get(key) if isinstance(summary, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(int(value), 0)


def _is_incomplete_resource(res, res_type):
    """True when Infracost marks a resource unsupported/unpriced or has unpriced components."""
    if res.get("free") is True or res.get("isFree") is True or _is_zero_cost_type(res_type):
        return False
    if res.get("isSupported") is False or res.get("isUnpriced") is True:
        return True
    if not _is_blank(res.get("monthlyCost", res.get("monthly_cost"))):
        return False
    if not _is_blank(res.get("hourlyCost", res.get("hourly_cost"))):
        return False
    components = res.get("costComponents")
    if isinstance(components, list) and len(components) > 0:
        return any(
            _is_blank(c.get("monthlyCost")) and _is_blank(c.get("price"))
            for c in components
            if isinstance(c, dict)
        )
    return False


def _has_unestimated_usage(res):
    components = res.get("costComponents")
    return isinstance(components, list) and any(
        isinstance(c, dict) and c.get("usageBased") is True and _is_blank(c.get("monthlyCost"))
        for c in components
    )


def estimate_status(res, res_type):
    """Classify one resource: complete, usage_unestimated (usage-based, no usage data) or incomplete."""
    if res.get("free") is True or res.get("isFree") is True or _is_zero_cost_type(res_type):
        return STATUS_COMPLETE
    if _is_incomplete_resource(res, res_type):
        return STATUS_USAGE if _has_unestimated_usage(res) else STATUS_INCOMPLETE
    return STATUS_COMPLETE


def analyze_infracost_json(json_path, *, billing_period="estimate", expected_currency="USD"):
    """Parse an Infracost breakdown JSON into records and count incomplete estimates.

    Incomplete = summary.totalUnsupportedResources, plus the larger of
    summary.totalUnpricedResources and the number of resources that are not free, not a known
    zero-cost type, and have neither monthlyCost nor hourlyCost. Summaries are read from the
    top level, falling back to the sum of per-project summaries.
    """
    path = Path(json_path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(f"Malformed Infracost JSON in '{path.name}': {exc}") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("projects"), list):
        raise SchemaValidationError(
            f"Invalid Infracost JSON schema in '{path.name}': missing 'projects' list"
        )

    top_currency = (payload.get("currency") or expected_currency).strip()
    records = []
    null_priced = 0
    statuses = {}
    project_summaries = []
    for project in payload["projects"]:
        if not isinstance(project, dict):
            raise SchemaValidationError(f"Invalid project entry in '{path.name}'")
        proj_name = (project.get("name") or "").strip()
        project_summaries.append(project.get("summary"))
        breakdown = project.get("breakdown")
        if isinstance(breakdown, dict) and isinstance(breakdown.get("resources"), list):
            resources = breakdown["resources"]
        elif isinstance(project.get("resources"), list):
            resources = project["resources"]
        else:
            resources = []

        for res in resources:
            name = (res.get("name") or "").strip()
            if not name:
                continue
            res_type = (res.get("resourceType") or name.split(".", 1)[0]).strip()
            status = estimate_status(res, res_type)
            if status != STATUS_COMPLETE:
                null_priced += 1
            key = (proj_name or "default", name)
            statuses[key] = max(status, statuses.get(key, status), key=_STATUS_RANK.__getitem__)
            raw_cost = res.get("monthlyCost", res.get("monthly_cost"))
            if _is_blank(raw_cost):
                continue
            cents = dollars_to_cents(raw_cost, f"{name}.monthlyCost")
            res_currency = (res.get("currency") or top_currency).strip()
            records.append(
                CostRecord(
                    source_type="infracost_json",
                    billing_period=billing_period,
                    provider=_infer_provider(res_type),
                    service=res_type,
                    resource_id=name,
                    effective_cents=cents,
                    billed_cents=cents,
                    currency=res_currency,
                    charge_category="Estimate",
                    project=proj_name,
                )
            )

    summaries = [payload.get("summary")] if isinstance(payload.get("summary"), dict) else project_summaries
    unsupported = sum(_summary_count(s, "totalUnsupportedResources") for s in summaries)
    unpriced = sum(_summary_count(s, "totalUnpricedResources") for s in summaries)
    return InfracostAnalysis(
        records=records,
        incomplete_resources=unsupported + max(unpriced, null_priced),
        project_count=len(payload["projects"]),
        resource_status=statuses,
    )


def load_infracost_json(json_path, *, billing_period="estimate", expected_currency="USD"):
    """Parse an Infracost breakdown/diff JSON file into validated CostRecord instances."""
    return analyze_infracost_json(
        json_path, billing_period=billing_period, expected_currency=expected_currency
    ).records
