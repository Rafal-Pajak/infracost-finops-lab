"""Schema-validated adapters mapping FOCUS 1.0 CSV and Infracost JSON into CostRecord."""
import csv
import json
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


def load_infracost_json(json_path, *, billing_period="estimate", expected_currency="USD"):
    """Parse an Infracost breakdown/diff JSON file into validated CostRecord instances."""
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
    for project in payload["projects"]:
        if not isinstance(project, dict):
            raise SchemaValidationError(f"Invalid project entry in '{path.name}'")
        proj_name = (project.get("name") or "").strip()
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
            raw_cost = res.get("monthlyCost", res.get("monthly_cost"))
            if raw_cost is None or (isinstance(raw_cost, str) and not raw_cost.strip()):
                continue
            cents = dollars_to_cents(raw_cost, f"{name}.monthlyCost")
            res_type = (res.get("resourceType") or name.split(".", 1)[0]).strip()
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
    return records
