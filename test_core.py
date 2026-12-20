"""Локальная проверка правил без сети, Docker и базы."""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from core import Snapshot, State, evaluate, confirmed, decimal_money

NOW=datetime(2026,12,20,tzinfo=timezone.utc)
THRESHOLD=Decimal("15")
GAP=timedelta(seconds=60)

def sample(t=NOW,total=5,reserved=0,revision=1,purchase="300"):
    return Snapshot(revision,t,total,reserved,Decimal("1000"),
                    Decimal(purchase) if purchase is not None else None,
                    Decimal("100"),Decimal("50"),Decimal("100"),Decimal("0"))

def step(state,stock,active=True,now=None):
    return evaluate(state,stock,active,now or (stock.observed_at if stock else NOW),THRESHOLD,GAP)

class GuardTests(unittest.TestCase):
    def test_positive_active(self):
        self.assertEqual(step(State(),sample()).reason,"available_active")
    def test_first_zero_holds(self):
        d=step(State(),sample(total=0))
        self.assertEqual((d.action,d.state.zeros),("hold",1))
    def test_two_zeros_pause(self):
        a=step(State(),sample(total=0))
        b=step(a.state,sample(NOW+GAP,total=0))
        self.assertEqual((b.action,b.state.zeros),("pause",2))
        self.assertTrue(confirmed(b,True).paused_by_guard)
    def test_reservation_is_subtracted(self):
        d=step(State(),sample(total=5,reserved=5))
        self.assertEqual(d.state.zeros,1)
    def test_positive_resets_zero(self):
        a=step(State(),sample(total=0))
        b=step(a.state,sample(NOW+GAP,total=1))
        self.assertEqual(b.state.zeros,0)
    def test_duplicate_does_not_advance(self):
        a=step(State(),sample(total=0))
        b=step(a.state,sample(total=0))
        self.assertEqual((b.reason,b.state.zeros),("duplicate_or_old",1))
    def test_too_soon_does_not_advance(self):
        a=step(State(),sample(total=0))
        b=step(a.state,sample(NOW+timedelta(seconds=30),total=0))
        self.assertEqual((b.reason,b.state.zeros),("too_soon",1))
    def test_connection_error_resets_sequence(self):
        a=step(State(),sample(total=0))
        b=step(a.state,None)
        c=step(b.state,sample(NOW+GAP,total=0))
        self.assertEqual((b.state.zeros,c.action,c.state.zeros),(0,"hold",1))
    def test_stale_data_no_action(self):
        d=step(State(zeros=1),sample(total=0),now=NOW+timedelta(minutes=4))
        self.assertEqual((d.action,d.state.zeros),("hold",0))
    def test_future_timestamp_no_action(self):
        d=step(State(),sample(NOW+GAP,total=0),now=NOW)
        self.assertEqual(d.reason,"invalid_stock")
    def test_invalid_reserve(self):
        d=step(State(zeros=1),sample(total=2,reserved=3))
        self.assertEqual((d.reason,d.state.zeros),("invalid_stock",0))
    def test_manual_pause_not_owned(self):
        d=step(State(),sample(),active=False)
        self.assertEqual((d.action,d.reason),("hold","manually_paused"))
    def test_high_margin_resume(self):
        d=step(State(paused_by_guard=True),sample(),active=False)
        self.assertEqual((d.action,d.margin_pct),("resume",Decimal("45")))
        self.assertFalse(confirmed(d,True).paused_by_guard)
    def test_low_margin_holds(self):
        d=step(State(paused_by_guard=True),sample(purchase="850"),active=False)
        self.assertEqual((d.action,d.reason,d.margin_pct),("hold","approval_required",Decimal("-10")))
    def test_missing_cost_holds(self):
        d=step(State(paused_by_guard=True),sample(purchase=None),active=False)
        self.assertEqual((d.action,d.margin_pct),("hold",None))
    def test_manual_approval_resumes(self):
        d=step(State(paused_by_guard=True,approved_revision=2),sample(revision=2,purchase="850"),active=False)
        self.assertEqual((d.action,d.reason),("resume","manual_approval"))
        self.assertIsNone(confirmed(d,True).approved_revision)
    def test_revision_change_invalidates_approval(self):
        d=step(State(paused_by_guard=True,approved_revision=1),sample(revision=2,purchase="850"),active=False)
        self.assertEqual(d.action,"hold")
        self.assertIsNone(d.state.approved_revision)
    def test_manual_approval_cannot_resume_empty(self):
        d=step(State(paused_by_guard=True,approved_revision=1),sample(total=0),active=False)
        self.assertEqual(d.action,"hold")
        self.assertIsNone(d.state.approved_revision)
    def test_manual_approval_invalid_stock_clears(self):
        self.assertIsNone(step(State(paused_by_guard=True,approved_revision=1),None,active=False).state.approved_revision)
    def test_zero_price_margin_unknown(self):
        self.assertIsNone(replace(sample(),sale_price=Decimal("0")).margin())
    def test_negative_cost_margin_unknown(self):
        self.assertIsNone(replace(sample(),fees=Decimal("-1")).margin())
    def test_threshold_inclusive(self):
        d=step(State(paused_by_guard=True),sample(purchase="600"),active=False)
        self.assertEqual((d.action,d.margin_pct),("resume",Decimal("15")))
    def test_failed_ad_ack_no_state_confirmation(self):
        d=step(State(zeros=1,last_seen=NOW),sample(NOW+GAP,total=0))
        with self.assertRaises(ValueError):
            confirmed(d,False)
    def test_other_product_independent(self):
        d=step(State(zeros=1,last_seen=NOW),sample(NOW+GAP,total=0))
        other=step(State(),sample(NOW+GAP,total=5))
        self.assertEqual((d.action,other.action),("pause","hold"))
    def test_decimal_validation(self):
        self.assertEqual(decimal_money("12.30"),Decimal("12.30"))
        for invalid in ("-1","NaN","Infinity","0.001","foo"):
            with self.assertRaises(ValueError):
                decimal_money(invalid)

if __name__=="__main__":
    unittest.main(verbosity=2)
