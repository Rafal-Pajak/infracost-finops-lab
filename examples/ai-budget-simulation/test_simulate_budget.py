import copy
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import simulate_budget as sb

BASE_POLICY = json.loads(sb.DEFAULT_POLICY.read_text(encoding="utf-8"))
APP = "search-assistant"     # budget $100, premium-chat: large-model primary, mid-model fallback allowed
NOFB = "checkout-assistant"  # budget $50, standard-chat: mid-model primary, fallback NOT allowed

# Round, flat prices so dollar amounts map to exact token counts (the shipped sample policy is
# exercised separately in TestSampleStream). large $10/M, mid $5/M, small $1/M, input = output.
ROUND_PRICES = {
    "large-model": {"input_per_token": "0.00001", "output_per_token": "0.00001"},
    "mid-model": {"input_per_token": "0.000005", "output_per_token": "0.000005"},
    "small-model": {"input_per_token": "0.000001", "output_per_token": "0.000001"},
}
PER_DOLLAR = {APP: 100_000, NOFB: 200_000}  # tokens per dollar on each application's primary model


def policy(mutate=None):
    raw = copy.deepcopy(BASE_POLICY)
    raw["models"] = copy.deepcopy(ROUND_PRICES)
    if mutate:
        mutate(raw)
    return sb.validate_policy(raw)


def sim(mutate=None):
    return sb.BudgetSimulator(policy(mutate))


def reserve(rid, app=APP, tin=0, tout=0, t=0, **kw):
    return dict({"event": "reserve", "request_id": rid, "application": app, "t": t,
                 "est_input_tokens": tin, "max_output_tokens": tout}, **kw)


def settle(rid, tin, tout, t=1):
    return {"event": "settle", "request_id": rid, "t": t, "actual_input_tokens": tin, "actual_output_tokens": tout}


def cancel(rid, t=1):
    return {"event": "cancel", "request_id": rid, "t": t}


def tokens(dollars, app=APP):
    return int(Decimal(dollars) * PER_DOLLAR[app])


def fill(s, dollars, app=APP):
    """Book `dollars` of settled spend on the primary model."""
    rid = f"fill-{app}-{dollars}"
    s.process(reserve(rid, app, 0, tokens(dollars, app)))
    s.process(settle(rid, 0, tokens(dollars, app)))


class TestBoundaries(unittest.TestCase):
    """Projected utilization after reservation, compared exactly in Decimal."""

    def decision(self, reserve_dollars, app=APP, spent=0):
        s = sim()
        if spent:
            fill(s, spent, app)
        return s.process(reserve("probe", app, 0, tokens(reserve_dollars, app)))["decision"]

    def test_just_below_70_is_normal_and_70_is_warning(self):
        self.assertEqual(self.decision(69), sb.NORMAL)
        self.assertEqual(self.decision(70), sb.WARNING)
        self.assertEqual(self.decision(84), sb.WARNING)

    def test_85_is_optimization(self):
        self.assertEqual(self.decision(85), sb.OPTIMIZATION)
        self.assertEqual(self.decision(94), sb.OPTIMIZATION)

    def test_95_is_fallback_band_and_99_still_admitted(self):
        self.assertEqual(self.decision(95), sb.FALLBACK)
        self.assertEqual(self.decision(99), sb.FALLBACK)

    def test_100_exactly_is_denied(self):
        self.assertEqual(self.decision(100), sb.DENIED)
        self.assertEqual(self.decision(50, spent=50), sb.DENIED)
        self.assertEqual(self.decision(101), sb.DENIED)

    def test_boundaries_hold_without_fallback_and_after_prior_spend(self):
        # $25 already settled on a $50 budget: projected = (25 + x) / 50
        expected = ((9, sb.NORMAL), (10, sb.WARNING), (17, sb.WARNING), (18, sb.OPTIMIZATION),
                    (22, sb.OPTIMIZATION), (23, sb.NEAR_LIMIT), (24, sb.NEAR_LIMIT), (25, sb.DENIED))
        for dollars, decision in expected:
            self.assertEqual(self.decision(dollars, NOFB, spent=25), decision, dollars)

    def test_one_token_either_side_of_each_threshold(self):
        # $10/M => 100,000 tokens per dollar; 70% of $100 = 7,000,000 tokens exactly.
        for threshold_tokens, below, at in ((7_000_000, sb.NORMAL, sb.WARNING),
                                            (8_500_000, sb.WARNING, sb.OPTIMIZATION),
                                            (9_500_000, sb.OPTIMIZATION, sb.FALLBACK),
                                            (10_000_000, sb.FALLBACK, sb.DENIED)):
            self.assertEqual(sim().process(reserve("a", tout=threshold_tokens - 1))["decision"], below)
            self.assertEqual(sim().process(reserve("b", tout=threshold_tokens))["decision"], at)

    def test_no_float_epsilon_at_a_boundary(self):
        r = sim().process(reserve("x", tin=3_500_000, tout=3_500_000))  # exactly $70.00
        self.assertEqual((r["decision"], r["reserved"]), (sb.WARNING, "70.00"))

    def test_defer_policy_defers_instead_of_denying(self):
        s = sim(lambda p: p.update(on_exhausted="defer"))
        self.assertEqual(s.process(reserve("r", tout=tokens(100)))["decision"], sb.DEFERRED)
        self.assertEqual(s.reserved(APP), 0)

    def test_denied_request_holds_no_reservation(self):
        s = sim()
        s.process(reserve("r", tout=tokens(100)))
        self.assertEqual(s.reserved(APP), 0)
        self.assertNotIn("r", s.reservations)


class TestFallback(unittest.TestCase):
    def test_95_band_reprices_on_approved_fallback(self):
        s = sim()
        fill(s, 90)
        r = s.process(reserve("fb", tout=tokens(6)))  # large $6 -> 96%: fallback band
        self.assertEqual((r["decision"], r["model"]), (sb.FALLBACK, "mid-model"))
        self.assertEqual(r["reserved"], "3.00")        # same tokens on mid-model ($5/M)
        self.assertEqual(r["utilization_pct_after"], "93.00")
        self.assertEqual(s.reservations["fb"]["model"], "mid-model")

    def test_fallback_not_used_when_application_disallows_it(self):
        s = sim()
        fill(s, 40, NOFB)
        r = s.process(reserve("r", NOFB, tout=tokens(8, NOFB)))  # 96%
        self.assertEqual((r["decision"], r["model"]), (sb.NEAR_LIMIT, "mid-model"))
        self.assertIn("FALLBACK_NOT_ALLOWED", r["reasons"])

    def test_below_the_fallback_band_never_switches_model(self):
        s = sim()
        fill(s, 80)
        r = s.process(reserve("r", tout=tokens(10)))  # 90%: optimization only
        self.assertEqual((r["decision"], r["model"]), (sb.OPTIMIZATION, "large-model"))

    def test_disallowed_requested_model_is_refused(self):
        for model in ("small-model", "nonexistent", "large-model-v2"):
            r = sim().process(reserve("r", tin=10, requested_model=model))
            self.assertEqual((r["decision"], r["reasons"]), (sb.REJECTED, ["DISALLOWED_MODEL"]), model)

    def test_application_without_fallback_cannot_request_one(self):
        s = sim()
        r = s.process(reserve("r", NOFB, tin=10, requested_model="small-model"))
        self.assertEqual((r["decision"], r["reasons"]), (sb.REJECTED, ["DISALLOWED_MODEL"]))
        self.assertEqual(s.reserved(NOFB), 0)

    def test_requested_approved_fallback_is_accepted(self):
        r = sim().process(reserve("r", APP, tin=10, requested_model="mid-model"))
        self.assertEqual((r["decision"], r["model"]), (sb.NORMAL, "mid-model"))

    def test_policy_rejects_unapproved_or_pricier_fallbacks(self):
        bad = [
            lambda p: p["applications"][NOFB].update(allow_fallback=True, allowed_fallback_models=["large-model"]),
            lambda p: p["applications"][APP].update(allowed_fallback_models=["nope"]),
            lambda p: p["applications"][APP].update(allow_fallback=False),  # fallbacks listed but disabled
            lambda p: p["inference_profiles"]["premium-chat"].update(approved_fallback_models=["small-model"]),
            lambda p: p["applications"][APP].update(allowed_fallback_models=["large-model"]),
            lambda p: p["models"].update({"mid-model": {"input_per_token": "0.01", "output_per_token": "0.01"}}),
        ]
        for mutate in bad:
            with self.assertRaises(ValueError):
                policy(mutate)


class TestConcurrentCompetition(unittest.TestCase):
    def test_second_request_competes_for_remaining_budget(self):
        s = sim()
        fill(s, 30, NOFB)  # $20 left on a $50 budget
        first = s.process(reserve("c1", NOFB, tout=tokens(12, NOFB), t=500))
        second = s.process(reserve("c2", NOFB, tout=tokens(12, NOFB), t=500))  # same instant
        self.assertIn(first["decision"], sb.ADMITTED)    # 42/50 = 84%
        self.assertEqual(second["decision"], sb.DENIED)  # 54/50: c1's reservation already holds the funds
        self.assertEqual(s.reserved(NOFB), Decimal("12"))

    def test_each_request_alone_would_fit(self):
        for rid in ("only-1", "only-2"):
            s = sim()
            fill(s, 30, NOFB)
            self.assertIn(s.process(reserve(rid, NOFB, tout=tokens(12, NOFB)))["decision"], sb.ADMITTED)

    def test_order_decides_the_winner(self):
        s = sim()
        fill(s, 30, NOFB)
        s.process(reserve("b", NOFB, tout=tokens(12, NOFB)))
        self.assertEqual(s.process(reserve("a", NOFB, tout=tokens(12, NOFB)))["decision"], sb.DENIED)

    def test_released_funds_are_available_to_the_next_request(self):
        s = sim()
        fill(s, 30, NOFB)
        s.process(reserve("c1", NOFB, tout=tokens(12, NOFB)))
        self.assertEqual(s.process(reserve("c2", NOFB, tout=tokens(12, NOFB)))["decision"], sb.DENIED)
        s.process(cancel("c1"))
        self.assertIn(s.process(reserve("c3", NOFB, tout=tokens(12, NOFB)))["decision"], sb.ADMITTED)

    def test_settling_below_the_reservation_frees_room_for_the_loser_to_retry(self):
        s = sim()
        fill(s, 30, NOFB)
        s.process(reserve("c1", NOFB, tout=tokens(12, NOFB)))
        self.assertEqual(s.process(reserve("c2", NOFB, tout=tokens(12, NOFB)))["decision"], sb.DENIED)
        s.process(settle("c1", 0, tokens(2, NOFB)))          # actual $2, $10 released
        self.assertIn(s.process(reserve("c2-retry", NOFB, tout=tokens(12, NOFB)))["decision"], sb.ADMITTED)


class TestIdempotency(unittest.TestCase):
    def test_same_request_id_replays_and_reserves_once(self):
        s = sim()
        req = reserve("dup", tin=1_000_000, tout=200_000)  # $10 + $2
        first = s.process(req)
        again = s.process(dict(req, t=5))
        self.assertTrue(again["idempotent_replay"])
        self.assertFalse(first["idempotent_replay"])
        self.assertEqual({k: v for k, v in again.items() if k != "idempotent_replay"},
                         {k: v for k, v in first.items() if k != "idempotent_replay"})
        self.assertEqual(s.reserved(APP), Decimal("12"))
        self.assertEqual(len([r for r in s.reservations.values() if r["state"] == "RESERVED"]), 1)

    def test_replay_of_a_denial_stays_a_denial_and_is_not_rate_counted(self):
        s = sim()
        req = reserve("big", tout=tokens(100))
        self.assertEqual(s.process(req)["decision"], sb.DENIED)
        for _ in range(20):
            self.assertEqual(s.process(req)["decision"], sb.DENIED)
        self.assertEqual(s.rate_windows[(APP, 0)], 1)

    def test_same_id_with_different_payload_is_a_conflict(self):
        s = sim()
        s.process(reserve("x", tin=100))
        r = s.process(reserve("x", tin=200))
        self.assertEqual((r["decision"], r["reasons"]), (sb.REJECTED, ["IDEMPOTENCY_CONFLICT"]))
        self.assertEqual(s.reserved(APP), Decimal("0.001"))

    def test_settle_and_cancel_are_idempotent(self):
        s = sim()
        s.process(reserve("x", tin=1_000_000, tout=200_000))
        first = s.process(settle("x", 1_000_000, 100_000))   # $11.00
        again = s.process(settle("x", 1_000_000, 100_000))
        self.assertTrue(again["idempotent_replay"])
        self.assertEqual(s.settled[APP], Decimal("11"))      # booked once
        s.process(reserve("y", tin=10))
        s.process(cancel("y", 2))
        self.assertTrue(s.process(cancel("y", 3))["idempotent_replay"])
        self.assertEqual(first["decision"], sb.SETTLED)

    def test_settle_retry_with_different_actuals_is_a_conflict(self):
        s = sim()
        s.process(reserve("x", tin=100))
        s.process(settle("x", 100, 0))
        r = s.process(settle("x", 50, 0))
        self.assertEqual(r["reasons"], ["IDEMPOTENCY_CONFLICT"])
        self.assertEqual(s.settled[APP], Decimal("0.001"))


class TestCancellationAndSettlement(unittest.TestCase):
    def test_cancel_releases_reservation_and_books_nothing(self):
        s = sim()
        s.process(reserve("x", tin=1_000_000, tout=200_000))
        self.assertEqual(s.reserved(APP), Decimal("12"))
        r = s.process(cancel("x"))
        self.assertEqual((r["decision"], r["released"]), (sb.CANCELLED, "12.00"))
        self.assertEqual((s.reserved(APP), s.settled[APP]), (0, 0))

    def test_settle_books_actual_cost_and_releases_the_reservation(self):
        s = sim()
        s.process(reserve("x", tin=1_000_000, tout=200_000))  # reserves $12.00
        r = s.process(settle("x", 900_000, 50_000))
        self.assertEqual((r["decision"], r["actual"], r["released"]), (sb.SETTLED, "9.50", "12.00"))
        self.assertEqual((s.reserved(APP), s.settled[APP]), (0, Decimal("9.5")))
        self.assertEqual(s.summary()[APP]["settled_cents"], 950)

    def test_settlement_uses_the_model_that_was_reserved(self):
        s = sim()
        fill(s, 90)
        r = s.process(reserve("fb", tout=tokens(6)))
        self.assertEqual(r["model"], "mid-model")
        out = s.process(settle("fb", 0, 100_000))
        self.assertEqual(out["actual"], "0.50")  # 100k tokens x $5/M, not the large-model $1.00

    def test_settle_overrun_is_booked_and_flagged(self):
        s = sim()
        s.process(reserve("x", tin=100, tout=100))
        r = s.process(settle("x", 1_000_000, 100))
        self.assertIn("ACTUAL_USAGE_EXCEEDED_RESERVATION", r["reasons"])
        self.assertEqual(s.settled[APP], Decimal("10.001"))

    def test_settle_without_or_after_cancel_is_refused(self):
        s = sim()
        self.assertEqual(s.process(settle("ghost", 1, 1))["reasons"], ["NO_ACTIVE_RESERVATION"])
        s.process(reserve("x", tin=10))
        s.process(cancel("x"))
        self.assertEqual(s.process(settle("x", 1, 1, t=2))["reasons"], ["RESERVATION_CANCELLED"])
        self.assertEqual(s.settled[APP], 0)

    def test_cancel_after_settle_is_refused(self):
        s = sim()
        s.process(reserve("x", tin=10))
        s.process(settle("x", 10, 0))
        self.assertEqual(s.process(cancel("x", 2))["reasons"], ["ALREADY_SETTLED"])
        self.assertEqual(s.settled[APP], Decimal("0.0001"))

    def test_settlement_lowers_utilization_below_reservation(self):
        s = sim()
        r = s.process(reserve("x", tin=1_000_000, tout=200_000))
        self.assertEqual(r["utilization_pct_after"], "12.00")
        r = s.process(settle("x", 1_000_000, 100_000))
        self.assertEqual(r["utilization_pct_after"], "11.00")

    def test_denied_request_cannot_be_settled(self):
        s = sim()
        s.process(reserve("big", tout=tokens(100)))
        self.assertEqual(s.process(settle("big", 1, 1))["reasons"], ["NO_ACTIVE_RESERVATION"])


class TestValidationAndLimits(unittest.TestCase):
    def test_bad_token_counts_raise(self):
        for bad in (1.5, 2.0, True, -1, float("nan"), float("inf"), "10", None, Decimal(1)):
            with self.assertRaises(ValueError, msg=repr(bad)):
                sim().process(reserve("x", tin=bad))
            with self.assertRaises(ValueError, msg=repr(bad)):
                sim().process(reserve("y", tout=bad))
        s = sim()
        s.process(reserve("z", tin=10))
        with self.assertRaises(ValueError):
            s.process({"event": "settle", "request_id": "z", "t": 1, "actual_input_tokens": 1.5, "actual_output_tokens": 0})

    def test_bad_events_and_policies_raise(self):
        for bad in ("x", {"event": "nope"}, {"event": "reserve", "request_id": ""}):
            with self.assertRaises(ValueError):
                sim().process(bad)
        for mutate in (lambda p: p["thresholds_pct"].update(warning=90), lambda p: p.update(currency="EUR"),
                       lambda p: p["models"]["large-model"].update(input_per_token="nan"),
                       lambda p: p["models"]["large-model"].update(input_per_token=0.000003),
                       lambda p: p["applications"][APP].update(budget="0"),
                       lambda p: p["applications"][APP].update(inference_profile="nope"),
                       lambda p: p.update(on_exhausted="ignore")):
            with self.assertRaises(ValueError):
                policy(mutate)

    def test_unknown_application_is_rejected(self):
        self.assertEqual(sim().process(reserve("x", "ghost", tin=1))["reasons"], ["UNKNOWN_APPLICATION"])

    def test_rate_limit_is_per_application_and_window(self):
        s = sim(lambda p: p["applications"][APP].update(rate_limit={"max_requests": 2, "window_seconds": 60}))
        d = [s.process(reserve(f"r{i}", tin=1, t=10))["decision"] for i in range(3)]
        self.assertEqual(d, [sb.NORMAL, sb.NORMAL, sb.RATE_LIMITED])
        self.assertEqual(s.process(reserve("other", NOFB, tin=1, t=10))["decision"], sb.NORMAL)
        self.assertEqual(s.process(reserve("next-window", tin=1, t=60))["decision"], sb.NORMAL)
        # 2 admitted in window 0 + 1 in window 1 = 3 tokens x $10/M; the limited request reserved nothing
        self.assertEqual(s.reserved(APP), Decimal("0.00003"))

    def test_budgets_are_separate_per_application(self):
        s = sim()
        fill(s, 49, NOFB)
        self.assertEqual(s.process(reserve("a", APP, tin=1_000_000))["decision"], sb.NORMAL)  # $10 of $100
        self.assertEqual(s.summary()[NOFB]["settled"], "49.00")

    def test_cost_allocation_and_profile_are_reported_per_application(self):
        summary = sim().summary()
        self.assertEqual(summary[APP]["cost_allocation"], {"cost_center": "CC-5200", "product_domain": "search-ai"})
        self.assertEqual(summary[NOFB]["inference_profile"], "standard-chat")


class TestSampleStream(unittest.TestCase):
    def setUp(self):
        self.report = sb.simulate()
        self.by = {}
        for r in self.report["results"]:
            self.by[(r["event"], r["request_id"], r["idempotent_replay"])] = r

    def test_sample_walks_through_every_band(self):
        d = {rid: r["decision"] for (ev, rid, rep), r in self.by.items() if ev == "reserve" and not rep}
        self.assertEqual(d["s-001"], sb.NORMAL)
        self.assertEqual(d["s-003"], sb.WARNING)
        self.assertEqual(d["s-004"], sb.OPTIMIZATION)
        self.assertEqual(d["s-005"], sb.FALLBACK)
        self.assertEqual(d["c-003"], sb.DENIED)
        self.assertEqual(d["c-004"], sb.NEAR_LIMIT)
        self.assertEqual(d["c-005"], sb.REJECTED)
        self.assertEqual(d["c-006"], sb.DENIED)

    def test_sample_retry_cancel_and_resubmit(self):
        self.assertTrue(self.by[("reserve", "c-002", True)]["idempotent_replay"])
        self.assertEqual(self.by[("cancel", "c-002", False)]["decision"], sb.CANCELLED)
        self.assertEqual(self.by[("reserve", "c-003b", False)]["decision"], sb.NORMAL)

    def test_sample_final_state(self):
        s = self.report["summary"]
        self.assertEqual((s[APP]["settled"], s[APP]["remaining"]), ("89.75", "10.25"))
        self.assertEqual((s[NOFB]["settled"], s[NOFB]["open_reservations"]), ("48.00", "0.00"))
        self.assertTrue(self.report["simulation_only"])

    def test_simulation_is_deterministic(self):
        self.assertEqual(json.dumps(sb.simulate()), json.dumps(sb.simulate()))

    def test_cli_writes_json_and_returns_zero(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "r.json"
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(sb.main(["--output", str(out)]), 0)
            self.assertIn("no live LLM calls", buf.getvalue())
            self.assertEqual(json.loads(out.read_text())["schema"], "AiBudgetSimulation/v1")
            bad = Path(d) / "bad.json"
            bad.write_text("{}")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(sb.main(["--policy", str(bad)]), 1)


if __name__ == "__main__":
    unittest.main()
