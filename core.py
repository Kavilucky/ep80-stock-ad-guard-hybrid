"""Чистая бизнес-логика. Действия по рекламе возвращаются как намерения."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

@dataclass(frozen=True)
class Snapshot:
    revision: int
    observed_at: datetime
    total: int
    reserved: int
    sale_price: Decimal | None = None
    purchase_price: Decimal | None = None
    fees: Decimal | None = None
    delivery: Decimal | None = None
    ad_cost: Decimal | None = None
    other_cost: Decimal | None = None

    @property
    def available(self):
        return self.total - self.reserved

    def margin(self):
        amounts = (self.sale_price, self.purchase_price, self.fees, self.delivery, self.ad_cost, self.other_cost)
        if any(x is None or not isinstance(x, Decimal) or not x.is_finite() or x < 0 for x in amounts):
            return None
        if self.sale_price <= 0:
            return None
        return (self.sale_price - sum(amounts[1:], Decimal("0"))) / self.sale_price * Decimal("100")

@dataclass(frozen=True)
class State:
    zeros: int = 0
    last_seen: datetime | None = None
    paused_by_guard: bool = False
    approved_revision: int | None = None

@dataclass(frozen=True)
class Decision:
    state: State
    action: str
    reason: str
    margin_pct: Decimal | None = None

def evaluate(state, snapshot, ad_active, now, min_margin, min_gap=timedelta(seconds=60), max_age=timedelta(minutes=3)):
    if not isinstance(min_margin, Decimal) or not min_margin.is_finite():
        raise ValueError("Некорректный порог маржи")
    valid = (
        snapshot is not None and isinstance(snapshot.total, int) and not isinstance(snapshot.total, bool)
        and isinstance(snapshot.reserved, int) and not isinstance(snapshot.reserved, bool)
        and 0 <= snapshot.reserved <= snapshot.total
        and snapshot.observed_at.tzinfo is not None and timedelta(0) <= now - snapshot.observed_at <= max_age
    )
    if not valid:
        return Decision(replace(state, zeros=0, approved_revision=None), "hold", "invalid_stock")
    if state.last_seen is not None and snapshot.observed_at <= state.last_seen:
        return Decision(state, "hold", "duplicate_or_old")
    approval = state.approved_revision if state.approved_revision == snapshot.revision else None
    margin = snapshot.margin()
    if snapshot.available > 0:
        state = replace(state, zeros=0, last_seen=snapshot.observed_at, approved_revision=approval)
        if ad_active:
            return Decision(replace(state, paused_by_guard=False, approved_revision=None), "hold", "available_active", margin)
        if not state.paused_by_guard:
            return Decision(replace(state, approved_revision=None), "hold", "manually_paused", margin)
        if margin is not None and margin >= min_margin:
            return Decision(replace(state, approved_revision=None), "resume", "margin_pass", margin)
        if approval is not None:
            return Decision(replace(state, approved_revision=None), "resume", "manual_approval", margin)
        return Decision(state, "hold", "approval_required", margin)
    # Слишком близкие нулевые замеры не увеличивают счетчик.
    if state.last_seen is not None and snapshot.observed_at - state.last_seen < min_gap:
        return Decision(replace(state, approved_revision=None), "hold", "too_soon", margin)
    state = replace(state, zeros=min(2, state.zeros + 1), last_seen=snapshot.observed_at, approved_revision=None)
    if state.zeros >= 2 and ad_active:
        return Decision(state, "pause", "two_zero_checks", margin)
    return Decision(state, "hold", "first_zero" if state.zeros == 1 else "already_paused", margin)

def confirmed(decision, acknowledged):
    """Флаг владения паузой меняется только при подтвержденном действии."""
    if not acknowledged:
        raise ValueError("Ответ рекламной площадки не подтвержден")
    if decision.action == "pause":
        return replace(decision.state, paused_by_guard=True)
    if decision.action == "resume":
        return replace(decision.state, paused_by_guard=False, approved_revision=None)
    return decision.state

def decimal_money(value):
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Некорректная сумма")
    if not result.is_finite() or result < 0 or result > Decimal("1000000000"):
        raise ValueError("Сумма вне допустимого диапазона")
    # Единая точность с полями NUMERIC(14,2) PostgreSQL.
    if result != result.quantize(Decimal("0.01")):
        raise ValueError("Сумма должна содержать не более двух знаков после запятой")
    return result
