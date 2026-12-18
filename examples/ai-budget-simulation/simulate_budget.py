#!/usr/bin/env python3
"""Local, deterministic AI budget reservation & model-fallback simulator (standard library only).

NO live LLM calls, no network, no cloud APIs: it replays a JSON event stream against a policy.

Model of the gateway
  * Every request first RESERVES its worst-case cost (est. input tokens x input price + max output
    tokens x output price). Utilization is judged on the *projected* spend after that reservation:
    settled spend + open reservations + this reservation.
  * Bands (demonstration thresholds, see budget_policy.json):
      < 70%        NORMAL
      70 - < 85%   WARNING
      85 - < 95%   OPTIMIZATION_RECOMMENDED
      95 - < 100%  FALLBACK: re-price on an approved cheaper model, only if the application allows
                   it (otherwise NEAR_LIMIT_NO_FALLBACK, still on the primary model)
      >= 100%      DENIED (or DEFERRED when the policy says so); no reservation is created
  * After the response the reservation is SETTLED against actual token usage (reservation released,
    actual cost booked), or CANCELLED (released, nothing booked).
  * A retry with the same request_id replays the stored result and never reserves twice.
  * A model that is not the primary or a fallback approved for that application is refused.

Money is Decimal, tokens are raw non-negative ints (floats, bools, negatives are rejected with
ValueError). Events are processed strictly in order, so "concurrent" requests are deterministic:
the first one holds its reservation and the next one competes for what is left.

A budget *alert* only notifies. Only a reservation made before the call actually holds funds.

Usage:
    python3 simulate_budget.py [--policy PATH] [--requests PATH] [--output PATH]
"""
import argparse
import json
import sys
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_POLICY = BASE_DIR / "budget_policy.json"
DEFAULT_REQUESTS = BASE_DIR / "sample-requests.json"

NORMAL = "NORMAL"
WARNING = "WARNING"
OPTIMIZATION = "OPTIMIZATION_RECOMMENDED"
FALLBACK = "FALLBACK"
NEAR_LIMIT = "NEAR_LIMIT_NO_FALLBACK"
DENIED = "DENIED"
DEFERRED = "DEFERRED"
RATE_LIMITED = "RATE_LIMITED"
REJECTED = "REJECTED"
SETTLED = "SETTLED"
CANCELLED = "CANCELLED"
ADMITTED = frozenset({NORMAL, WARNING, OPTIMIZATION, FALLBACK, NEAR_LIMIT})

HUNDRED = Decimal(100)


def token_count(value, label):
    """Raw non-negative int only: rejects 1.5, 2.0, True, -1, NaN, inf, strings and Decimals."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be a raw integer, got {type(value).__name__}: {value!r}")
    if value < 0:
        raise ValueError(f"{label} must not be negative, got {value!r}")
    return value


def money(value, label):
    """Decimal from a string/int (never a float) that is finite and non-negative."""
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError(f"{label} must be a decimal string, got {type(value).__name__}: {value!r}")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError(f"{label} is not a decimal number: {value!r}") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"{label} must be finite and non-negative, got {value!r}")
    return number


def cents(amount):
    return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def usd(amount):
    return f"{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


def load_policy(path=DEFAULT_POLICY):
    return validate_policy(json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal))


def validate_policy(raw):
    """Return a normalised policy; raise ValueError for anything inconsistent or unsafe."""
    if not isinstance(raw, dict) or raw.get("schema") != "AiBudgetPolicy/v1" or raw.get("currency") != "USD":
        raise ValueError("policy must be AiBudgetPolicy/v1 with currency USD")
    t = raw.get("thresholds_pct")
    keys = ("warning", "optimization", "fallback", "exhausted")
    if not isinstance(t, dict) or set(t) != set(keys):
        raise ValueError(f"thresholds_pct must define exactly {keys}")
    th = {k: money(t[k], f"threshold {k}") for k in keys}
    if not (0 < th["warning"] < th["optimization"] < th["fallback"] < th["exhausted"] == HUNDRED):
        raise ValueError("thresholds must be strictly increasing and end at 100")
    if raw.get("on_exhausted", "deny") not in ("deny", "defer"):
        raise ValueError("on_exhausted must be 'deny' or 'defer'")
    models = {}
    for name, p in (raw.get("models") or {}).items():
        models[name] = {"input": money(p.get("input_per_token"), f"{name} input price"),
                        "output": money(p.get("output_per_token"), f"{name} output price")}
    if not models:
        raise ValueError("policy defines no models")
    profiles = {}
    for name, p in (raw.get("inference_profiles") or {}).items():
        primary, fallbacks = p.get("primary_model"), p.get("approved_fallback_models")
        if primary not in models or not isinstance(fallbacks, list) or any(f not in models for f in fallbacks):
            raise ValueError(f"profile {name}: unknown model")
        profiles[name] = {"primary": primary, "approved": list(fallbacks)}
    apps = {}
    for name, a in (raw.get("applications") or {}).items():
        profile = profiles.get(a.get("inference_profile"))
        if profile is None:
            raise ValueError(f"application {name}: unknown inference_profile")
        allowed = a.get("allowed_fallback_models")
        if not isinstance(allowed, list) or not isinstance(a.get("allow_fallback"), bool):
            raise ValueError(f"application {name}: allow_fallback (bool) and allowed_fallback_models (list) required")
        primary = models[profile["primary"]]
        for model in allowed:
            if model not in profile["approved"]:
                raise ValueError(f"application {name}: fallback '{model}' is not approved by its inference profile")
            if models[model]["input"] > primary["input"] or models[model]["output"] > primary["output"] \
                    or models[model] == primary:
                raise ValueError(f"application {name}: fallback '{model}' is not cheaper than the primary model")
        if allowed and not a["allow_fallback"]:
            raise ValueError(f"application {name}: fallback models listed but allow_fallback is false")
        budget = money(a.get("budget"), f"{name} budget")
        if budget <= 0:
            raise ValueError(f"application {name}: budget must be positive")
        rl = a.get("rate_limit") or {}
        window = token_count(rl.get("window_seconds"), f"{name} rate_limit.window_seconds")
        limit = token_count(rl.get("max_requests"), f"{name} rate_limit.max_requests")
        if window < 1:
            raise ValueError(f"application {name}: rate_limit.window_seconds must be >= 1")
        alloc = a.get("cost_allocation") or {}
        if not all(isinstance(alloc.get(k), str) and alloc[k] for k in ("cost_center", "product_domain")):
            raise ValueError(f"application {name}: cost_allocation needs cost_center and product_domain")
        apps[name] = {"budget": budget, "profile": a["inference_profile"], "primary": profile["primary"],
                      "allow_fallback": a["allow_fallback"], "fallbacks": list(allowed),
                      "rate": (limit, window), "allocation": dict(alloc)}
    if not apps:
        raise ValueError("policy defines no applications")
    return {"thresholds": th, "on_exhausted": raw.get("on_exhausted", "deny"), "models": models,
            "profiles": profiles, "applications": apps}


class BudgetSimulator:
    def __init__(self, policy):
        self.policy = policy
        self.settled = {a: Decimal(0) for a in policy["applications"]}
        self.reservations = {}   # request_id -> record
        self.results = {}        # (event, request_id) -> (payload, result) for idempotent replay
        self.rate_windows = {}   # (app, window_index) -> count
        self.log = []

    # ---- helpers -------------------------------------------------------------------------
    def reserved(self, app):
        return sum((r["amount"] for r in self.reservations.values()
                    if r["app"] == app and r["state"] == "RESERVED"), Decimal(0))

    def committed(self, app):
        return self.settled[app] + self.reserved(app)

    def _cost(self, model, tokens_in, tokens_out):
        p = self.policy["models"][model]
        return Decimal(tokens_in) * p["input"] + Decimal(tokens_out) * p["output"]

    def _pct(self, amount, app):
        return amount * HUNDRED / self.policy["applications"][app]["budget"]

    def _band(self, projected, app):
        budget = self.policy["applications"][app]["budget"]
        th = self.policy["thresholds"]
        scaled = projected * HUNDRED  # compare projected*100 >= budget*threshold, exactly
        if scaled >= budget * th["exhausted"]:
            return "EXHAUSTED"
        if scaled >= budget * th["fallback"]:
            return "FALLBACK_BAND"
        if scaled >= budget * th["optimization"]:
            return OPTIMIZATION
        if scaled >= budget * th["warning"]:
            return WARNING
        return NORMAL

    def _result(self, event, rid, decision, **extra):
        out = {"event": event, "request_id": rid, "decision": decision, "idempotent_replay": False}
        out.update(extra)
        self.log.append(out)
        return out

    def _replay(self, key, payload):
        if key in self.results:
            stored_payload, stored = self.results[key]
            if stored_payload != payload:
                return self._result(key[0], key[1], REJECTED, reasons=["IDEMPOTENCY_CONFLICT"])
            replay = dict(stored, idempotent_replay=True)
            self.log.append(replay)
            return replay
        return None

    def _remember(self, key, payload, result):
        self.results[key] = (payload, dict(result))
        return result

    # ---- operations ----------------------------------------------------------------------
    def reserve(self, req):
        rid = _request_id(req)
        app_name = req.get("application")
        tin = token_count(req.get("est_input_tokens"), "est_input_tokens")
        tout = token_count(req.get("max_output_tokens"), "max_output_tokens")
        t = token_count(req.get("t"), "t")
        requested = req.get("requested_model")
        if requested is not None and not isinstance(requested, str):
            raise ValueError("requested_model must be a string")
        payload = (app_name, tin, tout, requested)
        replay = self._replay(("reserve", rid), payload)
        if replay:
            return replay
        done = lambda res: self._remember(("reserve", rid), payload, res)  # noqa: E731
        if rid in self.reservations:  # id already used by another event type
            return self._result("reserve", rid, REJECTED, reasons=["REQUEST_ID_IN_USE"])
        app = self.policy["applications"].get(app_name)
        if app is None:
            return done(self._result("reserve", rid, REJECTED, application=app_name, reasons=["UNKNOWN_APPLICATION"]))

        limit, window = app["rate"]
        bucket = (app_name, t // window)
        self.rate_windows[bucket] = self.rate_windows.get(bucket, 0) + 1
        if self.rate_windows[bucket] > limit:
            return done(self._result("reserve", rid, RATE_LIMITED, application=app_name,
                                     reasons=[f"RATE_LIMIT_{limit}_PER_{window}S"]))

        # Model choice: the client may only name the primary or a fallback this application approved.
        model = app["primary"]
        if requested is not None and requested != app["primary"]:
            if requested not in app["fallbacks"]:
                return done(self._result("reserve", rid, REJECTED, application=app_name, model=requested,
                                         reasons=["DISALLOWED_MODEL"]))
            model = requested

        base = self.committed(app_name)
        cost = self._cost(model, tin, tout)
        band = self._band(base + cost, app_name)
        reasons = []
        if band == "EXHAUSTED":
            decision = DEFERRED if self.policy["on_exhausted"] == "defer" else DENIED
            return done(self._result("reserve", rid, decision, application=app_name, model=model,
                                     requested_cost=usd(cost), utilization_pct_if_admitted=_p(self._pct(base + cost, app_name)),
                                     reasons=["BUDGET_EXHAUSTED"]))
        decision = band
        if band == "FALLBACK_BAND":
            decision = NEAR_LIMIT
            reasons.append("FALLBACK_NOT_ALLOWED")
            if app["allow_fallback"] and requested is None and model == app["primary"]:
                # cheapest approved fallback for this exact request; ties by name
                options = sorted((self._cost(m, tin, tout), m) for m in app["fallbacks"])
                for fb_cost, fb_model in options:
                    if self._band(base + fb_cost, app_name) != "EXHAUSTED":
                        model, cost, decision, reasons = fb_model, fb_cost, FALLBACK, ["REPRICED_ON_APPROVED_FALLBACK"]
                        break
                else:
                    return done(self._result("reserve", rid, DEFERRED if self.policy["on_exhausted"] == "defer" else DENIED,
                                             application=app_name, model=model, requested_cost=usd(cost),
                                             reasons=["FALLBACK_STILL_EXCEEDS_BUDGET"]))
            elif app["allow_fallback"]:
                reasons = ["EXPLICIT_MODEL_REQUESTED"]
        elif band == WARNING:
            reasons.append("EARLY_WARNING")
        elif band == OPTIMIZATION:
            reasons.append("OPTIMIZATION_RECOMMENDED")
        self.reservations[rid] = {"app": app_name, "model": model, "amount": cost, "state": "RESERVED",
                                  "max_out": tout, "est_in": tin, "t": t}
        projected = base + cost
        return done(self._result("reserve", rid, decision, application=app_name, model=model,
                                 reserved=usd(cost), utilization_pct_after=_p(self._pct(projected, app_name)),
                                 reasons=reasons))

    def settle(self, req):
        rid = _request_id(req)
        ain = token_count(req.get("actual_input_tokens"), "actual_input_tokens")
        aout = token_count(req.get("actual_output_tokens"), "actual_output_tokens")
        payload = (ain, aout)
        replay = self._replay(("settle", rid), payload)
        if replay:
            return replay
        res = self.reservations.get(rid)
        if res is None:
            return self._remember(("settle", rid), payload,
                                  self._result("settle", rid, REJECTED, reasons=["NO_ACTIVE_RESERVATION"]))
        if res["state"] != "RESERVED":
            return self._remember(("settle", rid), payload,
                                  self._result("settle", rid, REJECTED, reasons=[f"RESERVATION_{res['state']}"]))
        actual = self._cost(res["model"], ain, aout)
        res.update(state="SETTLED", actual=actual)
        self.settled[res["app"]] += actual
        overrun = actual - res["amount"]
        extra = {"overrun": usd(overrun)} if overrun > 0 else {}
        return self._remember(("settle", rid), payload, self._result(
            "settle", rid, SETTLED, application=res["app"], model=res["model"], reserved=usd(res["amount"]),
            actual=usd(actual), released=usd(res["amount"]),
            utilization_pct_after=_p(self._pct(self.committed(res["app"]), res["app"])),
            reasons=["ACTUAL_USAGE_EXCEEDED_RESERVATION"] if overrun > 0 else [], **extra))

    def cancel(self, req):
        rid = _request_id(req)
        payload = ()
        replay = self._replay(("cancel", rid), payload)
        if replay:
            return replay
        res = self.reservations.get(rid)
        if res is None:
            return self._remember(("cancel", rid), payload,
                                  self._result("cancel", rid, REJECTED, reasons=["NO_ACTIVE_RESERVATION"]))
        if res["state"] == "SETTLED":
            return self._remember(("cancel", rid), payload,
                                  self._result("cancel", rid, REJECTED, reasons=["ALREADY_SETTLED"]))
        res["state"] = "CANCELLED"
        return self._remember(("cancel", rid), payload, self._result(
            "cancel", rid, CANCELLED, application=res["app"], released=usd(res["amount"]),
            utilization_pct_after=_p(self._pct(self.committed(res["app"]), res["app"]))))

    def process(self, event):
        if not isinstance(event, dict):
            raise ValueError("event must be an object")
        handler = {"reserve": self.reserve, "settle": self.settle, "cancel": self.cancel}.get(event.get("event"))
        if handler is None:
            raise ValueError(f"unknown event type: {event.get('event')!r}")
        return handler(event)

    def run(self, events):
        return [self.process(e) for e in events]

    def summary(self):
        out = {}
        for app, cfg in self.policy["applications"].items():
            committed = self.committed(app)
            out[app] = {
                "budget": usd(cfg["budget"]), "settled": usd(self.settled[app]),
                "open_reservations": usd(self.reserved(app)), "remaining": usd(cfg["budget"] - committed),
                "utilization_pct": _p(self._pct(committed, app)), "cost_allocation": cfg["allocation"],
                "inference_profile": cfg["profile"], "settled_cents": cents(self.settled[app]),
            }
        return out


def _request_id(req):
    rid = req.get("request_id")
    if not isinstance(rid, str) or not rid.strip():
        raise ValueError("request_id must be a non-empty string")
    return rid


def _p(value):
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def load_events(path=DEFAULT_REQUESTS):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != "AiBudgetRequests/v1" or not isinstance(data.get("events"), list):
        raise ValueError("requests file must be AiBudgetRequests/v1 with an 'events' list")
    return data["events"]


def simulate(policy_path=DEFAULT_POLICY, requests_path=DEFAULT_REQUESTS):
    sim = BudgetSimulator(load_policy(policy_path))
    results = sim.run(load_events(requests_path))
    return {"schema": "AiBudgetSimulation/v1", "simulation_only": True, "results": results, "summary": sim.summary()}


def main(argv=None):
    p = argparse.ArgumentParser(description="Local AI budget reservation simulator (no live LLM calls).")
    p.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    p.add_argument("--requests", type=Path, default=DEFAULT_REQUESTS)
    p.add_argument("--output", type=Path, help="Write the JSON result here (default: print a table)")
    args = p.parse_args(argv)
    try:
        report = simulate(args.policy, args.requests)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("SIMULATION ONLY - no live LLM calls were made.")
    print(f"{'event':<8} {'request':<9} {'decision':<26} {'model':<12} {'amount':>9} {'util%':>7}  reasons")
    for r in report["results"]:
        amount = r.get("actual") or r.get("reserved") or r.get("released") or r.get("requested_cost") or ""
        print(f"{r['event']:<8} {r['request_id']:<9} {r['decision'] + (' (replay)' if r['idempotent_replay'] else ''):<26} "
              f"{r.get('model', ''):<12} {amount:>9} {r.get('utilization_pct_after', r.get('utilization_pct_if_admitted', '')):>7}  "
              f"{','.join(r.get('reasons', []))}")
    print()
    for app, s in report["summary"].items():
        print(f"{app}: budget ${s['budget']} settled ${s['settled']} reserved ${s['open_reservations']} "
              f"remaining ${s['remaining']} ({s['utilization_pct']}%) -> {s['cost_allocation']['cost_center']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
