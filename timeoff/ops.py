"""Pure domain operations — stateless, no I/O. DomainError is the only exception raised."""

from __future__ import annotations

import calendar
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Iterator

from .models import *


# ── Identity & time ───────────────────────────────────────────────────────────


def gen_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def now() -> datetime:
    return datetime.now(timezone.utc)


# ── Interval ops ──────────────────────────────────────────────────────────────


def _days(s: date, e: date) -> Iterable[date]:
    d = s
    while d <= e:
        yield d
        d += timedelta(days=1)


def anchor(iv: Interval) -> date:
    """Extract the reference date from an interval (for policy lookups)."""
    match iv:
        case FullDays(start=s):
            return s
        case PartialDay(date=d):
            return d


def charge(iv: Interval, emp: Employee, exclude_holidays: bool, holidays: frozenset[date]) -> int:
    """Calculate minutes charged for an interval, skipping non-working days."""
    match iv:
        case FullDays(start=s, end=e):
            if e < s:
                raise DomainError("invalid_interval", why="end before start")
            days = sum(1 for d in _days(s, e) if d.weekday() in emp.working_days and not (exclude_holidays and d in holidays))
            if days == 0:
                raise DomainError("invalid_interval", why="no working days in range")
            return days * emp.minutes_per_day
        case PartialDay(date=d, start_minute=sm, end_minute=em):
            if em <= sm:
                raise DomainError("invalid_interval", why="end_minute <= start_minute")
            if d.weekday() not in emp.working_days:
                raise DomainError("invalid_interval", why="not a working day")
            # Holiday partial days charge 0 rather than raising — the day exists but is free
            if exclude_holidays and d in holidays:
                return 0
            return em - sm


# ── Lifecycle transitions ─────────────────────────────────────────────────────


def initial_status(mode: ApprovalMode, ts: datetime) -> Pending | Approved:
    match mode:
        case "auto":
            return Approved("system", ts)
        case "admin":
            return Pending()


def transition(current: Lifecycle, d: Decision, at: datetime) -> Lifecycle:
    """Advance request lifecycle. Only Pending requests accept decisions."""
    match current, d:
        case Pending(), Approve(approver=a):
            return Approved(a, at)
        case Pending(), Deny(approver=a):
            return Denied(a, at)
        case Pending(), Cancel():
            return Cancelled(at)
    raise DomainError("invalid_transition", decision=type(d).__name__.lower(), current=type(current).__name__.lower())


# ── Balance & enforcement ─────────────────────────────────────────────────────


def enforce_balance(body: PolicyBody, available: int, requested: int, emp: EmployeeId, cat: Category) -> None:
    match body.negative:
        case Disallow():
            floor = 0
        case Allow(floor=f):
            floor = -f
    if available - requested < floor:
        raise DomainError("insufficient_balance", employee_id=emp, category=cat, available=available, requested=requested, floor=floor)


def compute_balance(ledger: Ledger, as_of: date) -> Balance:
    grants = ledger.live_grants(as_of)
    grant_ids = {g.id for g in grants}
    earned = sum(g.minutes for g in grants)
    # Only consumptions tied to live (non-expired) grants count against balance
    mine = [c for c in ledger.consumptions if c.grant_id in grant_ids]
    # Reserved = pending approval; Committed = approved and locked.
    # Released consumptions are intentionally excluded — they freed the minutes back.
    reserved = sum(c.minutes for c in mine if isinstance(c.status, Reserved))
    committed = sum(c.minutes for c in mine if isinstance(c.status, Committed))
    return Balance(ledger.employee_id, ledger.category, earned, reserved, committed, earned - reserved - committed)


def reserve_consumptions(
    ledger: Ledger, body: PolicyBody, charged: int, rid: RequestId, status: ConsumptionStatus, as_of: date
) -> tuple[Consumption, ...]:
    """Allocate charged minutes across grants FIFO by expiry; returns () for Unlimited."""
    if isinstance(body.accrual, Unlimited):
        return ()
    bal = compute_balance(ledger, as_of)
    enforce_balance(body, bal.available, charged, ledger.employee_id, ledger.category)
    # Drain nearest-expiry first; expires_on=None sorts to end via date.max.
    grants = [g for g in ledger.live_grants(as_of) if ledger.remaining(g) > 0]
    grants.sort(key=lambda g: (g.expires_on or date.max, g.granted_on))
    out, left = [], charged
    for g in grants:
        if left <= 0:
            break
        take = min(left, ledger.remaining(g))
        out.append(Consumption(ConsumptionId(gen_id("cons")), g.id, rid, take, status, now()))
        left -= take
    return tuple(out)


# ── Period arithmetic ─────────────────────────────────────────────────────────


def period_bounds(as_of: date, p: Period) -> tuple[date, date]:
    y, m = as_of.year, as_of.month
    match p:
        case "yearly":
            return date(y, 1, 1), date(y, 12, 31)
        case "monthly":
            return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
        case "quarterly":
            q = ((m - 1) // 3) * 3 + 1
            return date(y, q, 1), date(y, q + 2, calendar.monthrange(y, q + 2)[1])
        case "weekly":
            s = as_of - timedelta(days=as_of.weekday())
            return s, s + timedelta(days=6)


def prorate(amount: int, joined: date, ps: date, pe: date) -> int:
    """Scale a period grant by the fraction of the period the employee was active."""
    active_start = max(joined, ps)
    if active_start > pe:
        return 0
    active = (pe - active_start).days + 1
    total = (pe - ps).days + 1
    return amount * active // total


# ── Grant factories (eliminators over Accrual / CarryoverRule) ────────────────


def active_version(versions: Iterable[PolicyVersion], policy_id: PolicyId, as_of: date) -> PolicyVersion:
    """Find the policy version effective on as_of. Raises if none found."""
    for v in versions:
        if v.policy_id != policy_id:
            continue
        if as_of < v.effective_start:
            continue
        if v.effective_end and as_of > v.effective_end:
            continue
        return v
    raise DomainError("not_found", kind="policy_version", id=policy_id)


def accrual_grant(ver: PolicyVersion, emp: Employee, cat: Category, as_of: date, existing: Iterable[Grant]) -> Grant:
    """Eliminator over Accrual → Grant. Raises accrual_not_applicable or already_accrued."""
    match ver.body.accrual:
        case Unlimited() | PerWorked():
            raise DomainError("accrual_not_applicable", accrual_type=type(ver.body.accrual).__name__)
        case PerTime(amount=amt, period=p, proration=pro):
            ps, pe = period_bounds(as_of, p)
            # Idempotency guard: key is (version, period_start, employee).
            if any(
                isinstance(g.source, AccruedGrant)
                and g.source.policy_version_id == ver.id
                and g.source.period_start == ps
                and g.employee_id == emp.id
                for g in existing
            ):
                raise DomainError("already_accrued", policy_version_id=ver.id, period_start=ps)
            amount = prorate(amt, emp.joined_on, ps, pe) if pro else amt
            if amount <= 0:
                raise DomainError("already_accrued", policy_version_id=ver.id, period_start=ps, why="prorated amount is zero")
            return Grant(GrantId(gen_id("grnt")), emp.id, cat, amount, AccruedGrant(ver.id, ps, pe), as_of, pe)


def payroll_grant(
    ver: PolicyVersion, emp: EmployeeId, cat: Category, worked: int, event_id: PayrollEventId, period_end: date
) -> Grant:
    """Create a grant from payroll hours. Only valid for PerWorked accrual."""
    match ver.body.accrual:
        case Unlimited() | PerTime():
            raise DomainError("accrual_mismatch", expected="PerWorked", actual=type(ver.body.accrual).__name__)
        case PerWorked(earn=e, per_worked=pw):
            return Grant(
                GrantId(gen_id("grnt")), emp, cat, worked * e // pw, PayrollGrant(ver.id, event_id, worked), period_end, None
            )


def carryover_grant(
    ver: PolicyVersion, emp: EmployeeId, cat: Category, available: int, source_year: int, prior: GrantId
) -> Grant:
    """Roll unused balance into next year. Raises carryover_not_configured or no_carryover_balance."""
    match ver.body.carryover:
        case NoCarryover():
            raise DomainError("carryover_not_configured", policy_version_id=ver.id)
        case Carryover() if available <= 0:
            raise DomainError("no_carryover_balance", employee_id=emp, category=cat, available=available)
        case Carryover(cap=cap, expires_after_days=days):
            amt = min(available, cap) if cap is not None else available
            new_year = date(source_year + 1, 1, 1)
            exp = new_year + timedelta(days=days) if days else None
            return Grant(GrantId(gen_id("grnt")), emp, cat, amt, CarriedGrant(source_year, prior), new_year, exp)


# ── Snapshot queries (pure lookups over collections) ──────────────────────────


def find_employee(snap: Snapshot, id_: EmployeeId) -> Employee:
    for e in snap.employees:
        if e.id == id_:
            return e
    raise DomainError("not_found", kind="employee", id=id_)


def find_request(snap: Snapshot, id_: RequestId) -> Request:
    for r in snap.requests:
        if r.id == id_:
            return r
    raise DomainError("not_found", kind="request", id=id_)


def holidays_for(snap: Snapshot, company_id: CompanyId) -> frozenset[date]:
    return frozenset(h.date for h in snap.holidays if h.company_id == company_id)


def open_version(snap: Snapshot, policy_id: PolicyId) -> PolicyVersion:
    """Return the open (effective_end=None) version for policy_id. Raises not_found if none."""
    try:
        return next(v for v in snap.policy_versions if v.policy_id == policy_id and v.effective_end is None)
    except StopIteration:
        raise DomainError("not_found", kind="open_policy_version", id=policy_id)


def next_version_number(snap: Snapshot, policy_id: PolicyId) -> int:
    prior = [v.version for v in snap.policy_versions if v.policy_id == policy_id]
    if not prior:
        raise DomainError("not_found", kind="policy", id=policy_id)
    return max(prior) + 1


def active_policy_for(snap: Snapshot, emp: EmployeeId, cat: Category, as_of: date) -> tuple[Policy, PolicyVersion]:
    """Walk assignments to find the active policy+version for (employee, category, date)."""
    by_id = {p.id: p for p in snap.policies}
    for a in snap.assignments:
        if a.employee_id != emp:
            continue
        if as_of < a.effective_start:
            continue
        if a.effective_end and as_of > a.effective_end:
            continue
        pol = by_id.get(a.policy_id)
        if not pol or pol.category != cat:
            continue
        return pol, active_version(snap.policy_versions, pol.id, as_of)
    raise DomainError("no_active_policy", employee_id=emp, category=cat, as_of=as_of)


def build_ledger(snap: Snapshot, emp: EmployeeId, cat: Category) -> Ledger:
    """Assemble a Ledger (grants + consumptions) for one employee/category."""
    grants = tuple(g for g in snap.grants if g.employee_id == emp and g.category == cat)
    grant_ids = {g.id for g in grants}
    cons = tuple(c for c in snap.consumptions if c.grant_id in grant_ids)
    return Ledger(emp, cat, grants, cons)


def active_assignments(snap: Snapshot, as_of: date) -> Iterator[tuple[Employee, Policy, PolicyVersion]]:
    """Yield (employee, policy, version) triples for all active assignments on as_of."""
    by_pol = {p.id: p for p in snap.policies}
    by_emp = {e.id: e for e in snap.employees}
    for a in snap.assignments:
        if as_of < a.effective_start:
            continue
        if a.effective_end and as_of > a.effective_end:
            continue
        pol, emp = by_pol.get(a.policy_id), by_emp.get(a.employee_id)
        if not (pol and emp):
            continue
        try:
            ver = active_version(snap.policy_versions, pol.id, as_of)
        except DomainError:
            continue
        yield emp, pol, ver


def has_payroll_event(snap: Snapshot, event_id: PayrollEventId) -> bool:
    return any(isinstance(g.source, PayrollGrant) and g.source.event_id == event_id for g in snap.grants)
