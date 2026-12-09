"""Canonical internal CostRecord contract (Python standard library only)."""
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

SUPPORTED_CURRENCIES = frozenset({"USD"})


class SchemaValidationError(ValueError):
    """Raised when an input dataset violates the canonical FinOps schema contract."""


def dollars_to_cents(value, field_name="amount"):
    """Convert a numeric string, int, float, or Decimal to exact integer cents."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise SchemaValidationError(f"Missing numeric value for '{field_name}'")
    try:
        dec = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise SchemaValidationError(f"Invalid numeric value for '{field_name}': {value!r}") from exc
    if not dec.is_finite():
        raise SchemaValidationError(f"Non-finite numeric value for '{field_name}': {value!r}")
    return int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class CostRecord:
    """Immutable, currency-validated canonical cost line item."""

    source_type: str
    billing_period: str
    provider: str
    service: str
    resource_id: str
    effective_cents: int
    billed_cents: int
    currency: str = "USD"
    charge_category: str = "Usage"
    allocation_key: str = ""
    is_shared: bool = False
    cost_center: str = ""
    environment: str = ""
    tier: str = ""
    consumed_quantity: float = 0.0
    consumed_unit: str = ""
    project: str = ""
    metadata: dict = field(default_factory=dict, compare=False)

    def __post_init__(self):
        if self.currency.upper() not in SUPPORTED_CURRENCIES:
            raise SchemaValidationError(
                f"Unsupported currency '{self.currency}' for resource '{self.resource_id}' "
                f"(supported: {', '.join(sorted(SUPPORTED_CURRENCIES))})"
            )
        if not self.resource_id or not self.resource_id.strip():
            raise SchemaValidationError("CostRecord requires a non-empty 'resource_id'")
        if not self.billing_period or not self.billing_period.strip():
            raise SchemaValidationError("CostRecord requires a non-empty 'billing_period'")
        if not isinstance(self.effective_cents, int) or not isinstance(self.billed_cents, int):
            raise SchemaValidationError("Monetary fields 'effective_cents' and 'billed_cents' must be int")

    @property
    def effective_usd(self) -> float:
        return self.effective_cents / 100.0

    @property
    def billed_usd(self) -> float:
        return self.billed_cents / 100.0
