"""
Warp Time Off Tracking — single-file, LLM-compatible (JSON-only) CLI.

Shape:
  ADTs → Records → Ledger → Errors → SERDE
  Store (repository) → Pure Ops → Services → Domain (facade)
  Command ADT → tyro CLI → Pretty render
"""

from __future__ import annotations

import calendar
import json
import re
import sys
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Iterator, Literal, NewType, get_args, get_origin, get_type_hints

import tyro


# ──────────────────────────────────────────────────────────────────────────────
# 1. PRELUDE
# ──────────────────────────────────────────────────────────────────────────────

# NewType aliases for better type readability and distinction
EmployeeId = NewType("EmployeeId", str)
CompanyId = NewType("CompanyId", str)
PolicyId = NewType("PolicyId", str)
PolicyVersionId = NewType("PolicyVersionId", str)
AssignmentId = NewType("AssignmentId", str)
RequestId = NewType("RequestId", str)
ApprovalId = NewType("ApprovalId", str)
ApproverId = NewType("ApproverId", str)
LedgerEntryId = NewType("LedgerEntryId", str)
EventId = NewType("EventId", str)

Minutes = int
Period = Literal["weekly", "monthly", "quarterly", "yearly"]
ApprovalMode = Literal["auto", "admin"]

_VERSION = "0.4.0"


# ──────────────────────────────────────────────────────────────────────────────
# 2. ADTs  (sums of products; illegal states unrepresentable)
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class FullDays:
    start: date
    end: date


@dataclass
class PartialDay:
    date: date
    start_minute: int
    end_minute: int


Interval = FullDays | PartialDay


@dataclass
class Unlimited:
    pass


@dataclass
class PerTime:
    amount: int
    period: Period
    proration: bool = True


@dataclass
class PerWorked:
    earn: int
    per_worked: int


Accrual = Unlimited | PerTime | PerWorked


@dataclass
class Disallow:
    pass


@dataclass
class Allow:
    floor: int


NegBalance = Disallow | Allow


@dataclass
class NoCarryover:
    pass


@dataclass
class Carryover:
    cap: int | None
    expires_after_days: int | None


CarryoverRule = NoCarryover | Carryover


@dataclass
class AccruedGrant:
    policy_version_id: str
    period_start: date
    period_end: date


@dataclass
class PayrollGrant:
    policy_version_id: str
    event_id: str
    worked: int


@dataclass
class CarriedGrant:
    source_year: int
    prior_grant_id: str


GrantSource = AccruedGrant | PayrollGrant | CarriedGrant


@dataclass
class Reserved:
    pass


@dataclass
class Committed:
    at: datetime


@dataclass
class Released:
    at: datetime


ConsumptionStatus = Reserved | Committed | Released


@dataclass
class Pending:
    pass


@dataclass
class Approved:
    approver: str
    at: datetime


@dataclass
class Denied:
    approver: str
    at: datetime


@dataclass
class Cancelled:
    at: datetime


Lifecycle = Pending | Approved | Denied | Cancelled


@dataclass
class Approve:
    approver: str


@dataclass
class Deny:
    approver: str


@dataclass
class Cancel:
    pass


Decision = Approve | Deny | Cancel

_ADT_UNIONS = (Interval, Accrual, NegBalance, CarryoverRule, GrantSource, ConsumptionStatus, Lifecycle, Decision)


# ──────────────────────────────────────────────────────────────────────────────
# 2b. ADDITIONAL ADTs - Expiration & Tenure Rules
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class NoExpiration:
    """No expiration for carried-over time."""
    pass


@dataclass
class ExpireAfterNewYear:
    """Expire carried-over time N days after new year."""
    days_after: int


ExpirationRule = NoExpiration | ExpireAfterNewYear


@dataclass
class TenureBand:
    """Tenure-based accrual: switch accrual rule after N days of employment."""
    days_employed: int
    accrual: Accrual


# ──────────────────────────────────────────────────────────────────────────────
# 2c. LEDGER PAYLOADS - typed context for ledger entries
# ──────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class AccrualPayload:
    """Context for accrual-triggered ledger entries."""
    policy_version_id: str
    period_start: date
    period_end: date


@dataclass(frozen=True)
class PayrollPayload:
    """Context for payroll-triggered accrual entries."""
    policy_version_id: str
    period_start: date
    period_end: date
    worked_minutes: int


@dataclass(frozen=True)
class RequestPayload:
    """Context for request-triggered entries."""
    request_id: str


@dataclass(frozen=True)
class CarryoverPayload:
    """Context for carryover entries."""
    source_year: int
    expires_on: date | None


@dataclass(frozen=True)
class ExpirationPayload:
    """Context for expiration entries."""
    source_entry_id: str
    expires_on: date


@dataclass(frozen=True)
class ManualCorrectionPayload:
    """Context for manual correction entries."""
    note: str


LedgerPayload = AccrualPayload | PayrollPayload | RequestPayload | CarryoverPayload | ExpirationPayload | ManualCorrectionPayload


# ──────────────────────────────────────────────────────────────────────────────
# 3. RECORDS  (pure data; Snapshot is the single root type)
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class Company:
    id: str
    name: str


@dataclass
class Employee:
    id: str
    company_id: str
    name: str
    joined_on: date
    minutes_per_day: int = 480
    working_days: tuple[int, ...] = (0, 1, 2, 3, 4)


@dataclass
class Holiday:
    id: str
    company_id: str
    date: date
    name: str


@dataclass
class Policy:
    id: str
    company_id: str
    name: str
    category: str


@dataclass
class PolicyBody:
    accrual: Accrual
    negative: NegBalance
    carryover: CarryoverRule
    approval: ApprovalMode
    paid: bool
    exclude_holidays: bool


@dataclass
class PolicyVersion:
    id: str
    policy_id: str
    version: int
    effective_start: date
    effective_end: date | None
    body: PolicyBody
    created_at: datetime


@dataclass
class Assignment:
    id: str
    employee_id: str
    policy_id: str
    effective_start: date
    effective_end: date | None = None


@dataclass
class Grant:
    id: str
    employee_id: str
    category: str
    minutes: int
    source: GrantSource
    granted_on: date
    expires_on: date | None


@dataclass
class Consumption:
    id: str
    grant_id: str
    request_id: str
    minutes: int
    status: ConsumptionStatus
    at: datetime


@dataclass
class Request:
    id: str
    employee_id: str
    policy_version_id: str
    category: str
    interval: Interval
    charged: int
    status: Lifecycle
    reason: str
    submitted_at: datetime


@dataclass
class EmployeeWorkConfig:
    """Work configuration for an employee (minutes per day, working days)."""
    minutes_per_day: int = 480
    working_days: tuple[int, ...] = (0, 1, 2, 3, 4)


@dataclass
class ClosedRange:
    """A date range with both start and end dates."""
    start: date
    end: date


@dataclass
class OpenRange:
    """A date range with only a start date (open-ended)."""
    start: date


@dataclass
class Balance:
    employee_id: str
    category: str
    earned: int
    reserved: int
    committed: int
    available: int


@dataclass
class Snapshot:
    companies: tuple[Company, ...] = ()
    employees: tuple[Employee, ...] = ()
    holidays: tuple[Holiday, ...] = ()
    policies: tuple[Policy, ...] = ()
    policy_versions: tuple[PolicyVersion, ...] = ()
    assignments: tuple[Assignment, ...] = ()
    requests: tuple[Request, ...] = ()
    grants: tuple[Grant, ...] = ()
    consumptions: tuple[Consumption, ...] = ()


# Derive cls → field name from Snapshot's type hints (the single source of truth)
_FIELD_FOR: dict[type, str] = {get_args(hint)[0]: name for name, hint in get_type_hints(Snapshot).items()}


# ──────────────────────────────────────────────────────────────────────────────
# 3b. LEDGER ENTRY — structured log entry with typed payload
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class LedgerEntry:
    """A single ledger entry with typed payload context."""
    id: str
    employee_id: str
    category: str
    delta: str  # "Credit", "Debit", "Reserve", "Release", "Expire", etc.
    minutes: int
    reason: str  # "AccrualEarned", "RequestLifecycle", etc.
    payload: LedgerPayload
    created_at: datetime
    idempotency_key: str | None = None


# ──────────────────────────────────────────────────────────────────────────────
# 3c. COMPATIBILITY ALIASES — for test clarity and API consistency
# ──────────────────────────────────────────────────────────────────────────────
# Aliases to improve semantic clarity in tests and code
PolicyCore = PolicyBody
PolicyAssignment = Assignment
PerTimeAccrual = PerTime
PerWorkedTimeAccrual = PerWorked
UnlimitedAccrual = Unlimited
DisallowNegative = Disallow
AllowNegative = Allow
FullDaysInterval = FullDays
PartialDayInterval = PartialDay
TimeOffRequest = Request
CompanyHoliday = Holiday


# ──────────────────────────────────────────────────────────────────────────────
# 4. LEDGER  (per-(employee, category) slice; carries its own context)
# ──────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Ledger:
    employee_id: str
    category: str
    grants: tuple[Grant, ...]
    consumptions: tuple[Consumption, ...]

    def live_grants(self, as_of: date) -> list[Grant]:
        return [g for g in self.grants if g.expires_on is None or g.expires_on >= as_of]

    def remaining(self, g: Grant) -> int:
        used = sum(c.minutes for c in self.consumptions if c.grant_id == g.id and not isinstance(c.status, Released))
        return g.minutes - used


# ──────────────────────────────────────────────────────────────────────────────
# 5. ERRORS  (one class, template-driven; raised freely, caught only at CLI)
# ──────────────────────────────────────────────────────────────────────────────
_ERR: dict[str, str] = {
    "insufficient_balance": "{employee_id} has {available} min available (floor {floor}); needs {requested}",
    "no_active_policy": "no active {category} policy for {employee_id} on {as_of}",
    "invalid_interval": "invalid interval: {why}",
    "invalid_transition": "cannot {decision} a {current} request",
    "duplicate_event": "event '{event_id}' already processed",
    "accrual_mismatch": "expected {expected} accrual, got {actual}",
    "assignment_overlap": "employee {employee_id} already has an active assignment for policy {policy_id}",
    "not_found": "{kind} '{id}' not found",
}


class DomainError(Exception):
    def __init__(self, code: str, **details):
        self.code, self.details = code, details
        super().__init__(_ERR[code].format(**details))


# ──────────────────────────────────────────────────────────────────────────────
# 6. SERDE  (recursive dataclass ↔ JSON via type hints; no dependencies)
# ──────────────────────────────────────────────────────────────────────────────
_UNION_VARIANTS: dict[str, type] = {cls.__name__: cls for union in _ADT_UNIONS for cls in get_args(union)}


def to_dict(obj) -> object:
    """Recursively convert a dataclass tree to JSON-ready dicts."""
    if isinstance(obj, (str, int, float, bool, type(None))):
        return obj
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    if isinstance(obj, (list, tuple)):
        return [to_dict(x) for x in obj]
    if hasattr(obj, "__dataclass_fields__"):
        d = {k: to_dict(getattr(obj, k)) for k in obj.__dataclass_fields__}
        if type(obj).__name__ in _UNION_VARIANTS:
            d["type"] = type(obj).__name__
        return d
    return obj


def from_dict(val, hint: type) -> object:
    """Recursively structure a JSON value into typed dataclasses."""
    origin = get_origin(hint)

    # Union (e.g. FullDays | PartialDay) — dispatch on "type" tag
    if origin is type(int | str):  # types.UnionType
        if isinstance(val, dict) and "type" in val:
            cls = _UNION_VARIANTS[val["type"]]
            return from_dict(val, cls)
        # Optional[X] / X | None
        args = get_args(hint)
        if type(None) in args:
            if val is None:
                return None
            real = next(a for a in args if a is not type(None))
            return from_dict(val, real)

    if hint is date:
        return date.fromisoformat(val) if isinstance(val, str) else val
    if hint is datetime:
        return datetime.fromisoformat(val) if isinstance(val, str) else val
    if hint in (str, int, float, bool) or isinstance(val, hint if isinstance(hint, type) else object):
        if isinstance(val, (str, int, float, bool, type(None))):
            return val

    # tuple[X, ...] — variable-length homogeneous
    if origin is tuple:
        args = get_args(hint)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(from_dict(x, args[0]) for x in val)
        return tuple(from_dict(x, a) for x, a in zip(val, args))

    # dataclass
    if isinstance(hint, type) and hasattr(hint, "__dataclass_fields__"):
        hints = get_type_hints(hint)
        filtered = {k: v for k, v in val.items() if k != "type"}
        return hint(**{k: from_dict(filtered[k], hints[k]) for k in hint.__dataclass_fields__ if k in filtered})

    return val


# ──────────────────────────────────────────────────────────────────────────────
# 7. PURE OPS  (total functions over domain values; no I/O)
# ──────────────────────────────────────────────────────────────────────────────
def _gen(p: str) -> str:
    return f"{p}_{uuid.uuid4().hex[:12]}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _days(s: date, e: date) -> Iterable[date]:
    d = s
    while d <= e:
        yield d
        d += timedelta(days=1)


def anchor(iv: Interval) -> date:
    match iv:
        case FullDays(start=s):
            return s
        case PartialDay(date=d):
            return d


def charge(iv: Interval, emp: Employee, exclude_holidays: bool, holidays: frozenset[date]) -> int:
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
            if exclude_holidays and d in holidays:
                return 0
            return em - sm


def initial_status(mode: ApprovalMode, ts: datetime) -> Pending | Approved:
    match mode:
        case "auto":
            return Approved("system", ts)
        case "admin":
            return Pending()


def transition(current: Lifecycle, d: Decision, at: datetime) -> Lifecycle:
    match current, d:
        case Pending(), Approve(approver=a):
            return Approved(a, at)
        case Pending(), Deny(approver=a):
            return Denied(a, at)
        case Pending(), Cancel():
            return Cancelled(at)
    raise DomainError("invalid_transition", decision=type(d).__name__.lower(), current=type(current).__name__.lower())


def enforce_balance(body: PolicyBody, available: int, requested: int, emp: str, cat: str) -> None:
    match body.negative:
        case Disallow():
            floor = 0
        case Allow(floor=f):
            floor = -f
    if available - requested < floor:
        raise DomainError("insufficient_balance", employee_id=emp, category=cat, available=available, requested=requested, floor=floor)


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


def _prorate(amount: int, joined: date, ps: date, pe: date) -> int:
    active_start = max(joined, ps)
    if active_start > pe:
        return 0
    active = (pe - active_start).days + 1
    total = (pe - ps).days + 1
    return amount * active // total


def compute_balance(ledger: Ledger, as_of: date) -> Balance:
    grants = ledger.live_grants(as_of)
    grant_ids = {g.id for g in grants}
    earned = sum(g.minutes for g in grants)
    mine = [c for c in ledger.consumptions if c.grant_id in grant_ids]
    reserved = sum(c.minutes for c in mine if isinstance(c.status, Reserved))
    committed = sum(c.minutes for c in mine if isinstance(c.status, Committed))
    return Balance(ledger.employee_id, ledger.category, earned, reserved, committed, earned - reserved - committed)


def reserve_consumptions(
    ledger: Ledger, body: PolicyBody, charged: int, rid: str, status: ConsumptionStatus, as_of: date
) -> tuple[Consumption, ...]:
    """Allocate `charged` minutes across unexpired grants, FIFO by expiry.
    Enforces body.negative; returns () for Unlimited accruals."""
    if isinstance(body.accrual, Unlimited):
        return ()
    bal = compute_balance(ledger, as_of)
    enforce_balance(body, bal.available, charged, ledger.employee_id, ledger.category)
    grants = [g for g in ledger.live_grants(as_of) if ledger.remaining(g) > 0]
    grants.sort(key=lambda g: (g.expires_on or date.max, g.granted_on))
    out, left = [], charged
    for g in grants:
        if left <= 0:
            break
        take = min(left, ledger.remaining(g))
        out.append(Consumption(_gen("cons"), g.id, rid, take, status, _now()))
        left -= take
    return tuple(out)


def active_version(versions: Iterable[PolicyVersion], policy_id: str, as_of: date) -> PolicyVersion:
    for v in versions:
        if v.policy_id != policy_id:
            continue
        if as_of < v.effective_start:
            continue
        if v.effective_end and as_of > v.effective_end:
            continue
        return v
    raise DomainError("not_found", kind="policy_version", id=policy_id)


def accrual_grant(ver: PolicyVersion, emp: Employee, cat: str, as_of: date, existing: Iterable[Grant]) -> Grant | None:
    """Eliminator over Accrual → optional AccruedGrant for the current period.
    Idempotent: returns None if a matching grant already exists."""
    match ver.body.accrual:
        case Unlimited() | PerWorked():
            return None
        case PerTime(amount=amt, period=p, proration=pro):
            ps, pe = period_bounds(as_of, p)
            if any(
                isinstance(g.source, AccruedGrant)
                and g.source.policy_version_id == ver.id
                and g.source.period_start == ps
                and g.employee_id == emp.id
                for g in existing
            ):
                return None
            amount = _prorate(amt, emp.joined_on, ps, pe) if pro else amt
            if amount <= 0:
                return None
            return Grant(_gen("grnt"), emp.id, cat, amount, AccruedGrant(ver.id, ps, pe), as_of, pe)


def payroll_grant(ver: PolicyVersion, emp: str, cat: str, worked: int, event_id: str, period_end: date) -> Grant:
    match ver.body.accrual:
        case Unlimited() | PerTime():
            raise DomainError("accrual_mismatch", expected="PerWorked", actual=type(ver.body.accrual).__name__)
        case PerWorked(earn=e, per_worked=pw):
            return Grant(_gen("grnt"), emp, cat, worked * e // pw, PayrollGrant(ver.id, event_id, worked), period_end, None)


def carryover_grant(ver: PolicyVersion, emp: str, cat: str, available: int, source_year: int, prior: str) -> Grant | None:
    match ver.body.carryover:
        case NoCarryover():
            return None
        case Carryover() if available <= 0:
            return None
        case Carryover(cap=cap, expires_after_days=days):
            amt = min(available, cap) if cap is not None else available
            new_year = date(source_year + 1, 1, 1)
            exp = new_year + timedelta(days=days) if days else None
            return Grant(_gen("grnt"), emp, cat, amt, CarriedGrant(source_year, prior), new_year, exp)


# ──────────────────────────────────────────────────────────────────────────────
# 8. STORE  (Snapshot is the single ADT for all state; one file on disk)
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class Store:
    path: Path
    _snap: Snapshot = field(default_factory=Snapshot)

    @classmethod
    def open(cls, path: Path) -> Store:
        if path.exists():
            return cls(path, from_dict(json.loads(path.read_text()), Snapshot))
        return cls(path)

    def flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(to_dict(self._snap), indent=2, default=str))

    # ─── typed access  (record class → collection tuple) ──────────────────
    def all(self, cls: type) -> tuple:
        return getattr(self._snap, _FIELD_FOR[cls])

    def load(self, key: str) -> tuple:
        return getattr(self._snap, key)

    def _put(self, cls: type, items: tuple) -> None:
        self._snap = replace(self._snap, **{_FIELD_FOR[cls]: items})

    def save(self, record) -> None:
        cls = type(record)
        self._put(cls, (*self.all(cls), record))

    def save_all(self, records: Iterable) -> None:
        records = tuple(records)
        if not records:
            return
        cls = type(records[0])
        self._put(cls, (*self.all(cls), *records))

    def update(self, updated) -> None:
        cls = type(updated)
        self._put(cls, tuple(updated if x.id == updated.id else x for x in self.all(cls)))

    # ─── domain queries ────────────────────────────────────────────────────
    def employee(self, id_: str) -> Employee:
        for e in self.all(Employee):
            if e.id == id_:
                return e
        raise DomainError("not_found", kind="employee", id=id_)

    def request(self, id_: str) -> Request:
        for r in self.all(Request):
            if r.id == id_:
                return r
        raise DomainError("not_found", kind="request", id=id_)

    def holidays_for(self, company_id: str) -> frozenset[date]:
        return frozenset(h.date for h in self.all(Holiday) if h.company_id == company_id)

    def open_version(self, policy_id: str) -> PolicyVersion | None:
        return next((v for v in self.all(PolicyVersion) if v.policy_id == policy_id and v.effective_end is None), None)

    def next_version_number(self, policy_id: str) -> int:
        prior = [v.version for v in self.all(PolicyVersion) if v.policy_id == policy_id]
        if not prior:
            raise DomainError("not_found", kind="policy", id=policy_id)
        return max(prior) + 1

    def active_policy_for(self, emp: str, cat: str, as_of: date) -> tuple[Policy, PolicyVersion]:
        by_id = {p.id: p for p in self.all(Policy)}
        versions = self.all(PolicyVersion)
        for a in self.all(Assignment):
            if a.employee_id != emp:
                continue
            if as_of < a.effective_start:
                continue
            if a.effective_end and as_of > a.effective_end:
                continue
            pol = by_id.get(a.policy_id)
            if not pol or pol.category != cat:
                continue
            return pol, active_version(versions, pol.id, as_of)
        raise DomainError("no_active_policy", employee_id=emp, category=cat, as_of=as_of)

    def active_ledger_for(self, emp: str, cat: str, as_of: date) -> Ledger:
        grants = tuple(g for g in self.all(Grant) if g.employee_id == emp and g.category == cat)
        grant_ids = {g.id for g in grants}
        cons = tuple(c for c in self.all(Consumption) if c.grant_id in grant_ids)
        return Ledger(emp, cat, grants, cons)

    def active_assignments(self, as_of: date) -> Iterator[tuple[Employee, Policy, PolicyVersion]]:
        by_pol = {p.id: p for p in self.all(Policy)}
        by_emp = {e.id: e for e in self.all(Employee)}
        versions = self.all(PolicyVersion)
        for a in self.all(Assignment):
            if as_of < a.effective_start:
                continue
            if a.effective_end and as_of > a.effective_end:
                continue
            pol, emp = by_pol.get(a.policy_id), by_emp.get(a.employee_id)
            if not (pol and emp):
                continue
            try:
                ver = active_version(versions, pol.id, as_of)
            except DomainError:
                continue
            yield emp, pol, ver

    def has_payroll_event(self, event_id: str) -> bool:
        return any(isinstance(g.source, PayrollGrant) and g.source.event_id == event_id for g in self.all(Grant))

    def transition_reserved(self, rid: str, new: ConsumptionStatus) -> None:
        self._put(
            Consumption,
            tuple(replace(c, status=new) if c.request_id == rid and isinstance(c.status, Reserved) else c for c in self.all(Consumption)),
        )

    def snapshot(self) -> Snapshot:
        return self._snap

    def init(self, reset: bool = False) -> None:
        if reset:
            self._snap = Snapshot()


# ──────────────────────────────────────────────────────────────────────────────
# 9. SERVICES  (thin; each method is orchestration)
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class OrgService:
    store: Store

    def add_company(self, id_: str, name: str) -> Company:
        c = Company(id_, name)
        self.store.save(c)
        return c

    def add_employee(self, id_: str, company_id: str, name: str, joined_on: date, minutes_per_day: int = 480) -> Employee:
        e = Employee(id_, company_id, name, joined_on, minutes_per_day)
        self.store.save(e)
        return e

    def add_holiday(self, company_id: str, dt: date, name: str) -> Holiday:
        h = Holiday(_gen("hol"), company_id, dt, name)
        self.store.save(h)
        return h


@dataclass
class PolicyService:
    store: Store

    def create(self, company_id: str, name: str, category: str, body: PolicyBody, effective_start: date) -> PolicyVersion:
        pol = Policy(_gen("pol"), company_id, name, category)
        ver = PolicyVersion(_gen("pv"), pol.id, 1, effective_start, None, body, _now())
        self.store.save(pol)
        self.store.save(ver)
        return ver

    def publish(self, policy_id: str, body: PolicyBody, effective_start: date) -> PolicyVersion:
        if open_v := self.store.open_version(policy_id):
            self.store.update(replace(open_v, effective_end=effective_start - timedelta(days=1)))
        ver = PolicyVersion(_gen("pv"), policy_id, self.store.next_version_number(policy_id), effective_start, None, body, _now())
        self.store.save(ver)
        return ver

    def assign(self, employee_id: str, policy_id: str, effective_start: date, effective_end: date | None = None) -> Assignment:
        pol = next((p for p in self.store.all(Policy) if p.id == policy_id), None)
        if pol:
            for a in self.store.all(Assignment):
                if a.employee_id == employee_id and a.policy_id == policy_id:
                    if effective_end is None or a.effective_end is None or a.effective_start <= effective_end:
                        raise DomainError("assignment_overlap", employee_id=employee_id, policy_id=policy_id)
        a = Assignment(_gen("asgn"), employee_id, policy_id, effective_start, effective_end)
        self.store.save(a)
        return a


@dataclass
class RequestService:
    store: Store

    def submit(self, employee_id: str, category: str, interval: Interval, reason: str = "") -> Request:
        emp = self.store.employee(employee_id)
        _, ver = self.store.active_policy_for(employee_id, category, anchor(interval))
        holidays = self.store.holidays_for(emp.company_id)
        charged = charge(interval, emp, ver.body.exclude_holidays, holidays)

        rid, ts = _gen("req"), _now()
        status = initial_status(ver.body.approval, ts)
        cstat: ConsumptionStatus = Committed(ts) if isinstance(status, Approved) else Reserved()
        ledger = self.store.active_ledger_for(employee_id, category, ts.date())
        cons = reserve_consumptions(ledger, ver.body, charged, rid, cstat, ts.date())

        req = Request(rid, employee_id, ver.id, category, interval, charged, status, reason, ts)
        self.store.save(req)
        self.store.save_all(cons)
        return req

    def decide(self, request_id: str, decision: Decision) -> Request:
        req = self.store.request(request_id)
        ts = _now()
        new_status = transition(req.status, decision, ts)
        new_cstat: ConsumptionStatus = Committed(ts) if isinstance(decision, Approve) else Released(ts)
        self.store.transition_reserved(request_id, new_cstat)
        updated = replace(req, status=new_status)
        self.store.update(updated)
        return updated

    def approve(self, rid: str, approver: str) -> Request:
        return self.decide(rid, Approve(approver))

    def deny(self, rid: str, approver: str) -> Request:
        return self.decide(rid, Deny(approver))

    def cancel(self, rid: str) -> Request:
        return self.decide(rid, Cancel())


@dataclass
class LedgerService:
    store: Store

    def run_accrual(self, as_of: date) -> tuple[Grant, ...]:
        out: list[Grant] = []
        for emp, pol, ver in self.store.active_assignments(as_of):
            existing = list(self.store.all(Grant)) + out
            if g := accrual_grant(ver, emp, pol.category, as_of, existing):
                out.append(g)
        self.store.save_all(out)
        return tuple(out)

    def process_payroll(self, employee_id: str, category: str, worked: int, period_end: date, event_id: str) -> Grant:
        if self.store.has_payroll_event(event_id):
            raise DomainError("duplicate_event", event_id=event_id)
        _, ver = self.store.active_policy_for(employee_id, category, period_end)
        g = payroll_grant(ver, employee_id, category, worked, event_id, period_end)
        self.store.save(g)
        return g

    def apply_carryover(self, employee_id: str, category: str, source_year: int) -> Grant | None:
        as_of = date(source_year, 12, 31)
        _, ver = self.store.active_policy_for(employee_id, category, as_of)
        ledger = self.store.active_ledger_for(employee_id, category, as_of)
        bal = compute_balance(ledger, as_of)
        prior = max(ledger.live_grants(as_of), key=ledger.remaining, default=None)
        if prior is None:
            return None
        if g := carryover_grant(ver, employee_id, category, bal.available, source_year, prior.id):
            self.store.save(g)
        return g

    def balance(self, employee_id: str, category: str, as_of: date | None = None) -> Balance:
        at = as_of or date.today()
        return compute_balance(self.store.active_ledger_for(employee_id, category, at), at)


# ──────────────────────────────────────────────────────────────────────────────
# 10. DOMAIN FACADE
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class Domain:
    store: Store
    org: OrgService
    policies: PolicyService
    requests: RequestService
    ledger: LedgerService

    @classmethod
    def from_store(cls, store: Store) -> Domain:
        return cls(store, OrgService(store), PolicyService(store), RequestService(store), LedgerService(store))


# ──────────────────────────────────────────────────────────────────────────────
# 11. COMMANDS  (tagged union → tyro subcommands)
# ──────────────────────────────────────────────────────────────────────────────
# Each Command is a thin value object that resolves to a domain call in `execute`.
# Flat primitive fields give a flag-per-argument CLI that's easy to script.


@dataclass
class Init:
    reset: bool = False


@dataclass
class Demo:
    pass


@dataclass
class CompanyAdd:
    id: str
    name: str


@dataclass
class EmployeeAdd:
    id: str
    company_id: str
    name: str
    joined_on: date
    minutes_per_day: int = 480


@dataclass
class HolidayAdd:
    company_id: str
    date: date
    name: str


# Kind-specific Commands are clearer than one polymorphic "policy.create".
@dataclass
class PolicyCreateUnlimited:
    company_id: str
    name: str
    category: str
    effective_start: date
    approval: ApprovalMode = "admin"
    paid: bool = True
    exclude_holidays: bool = True


@dataclass
class PolicyCreatePerTime:
    company_id: str
    name: str
    category: str
    effective_start: date
    amount_minutes: int
    period: Period = "yearly"
    proration: bool = True
    allow_negative_floor: int = 0
    carryover_cap: int | None = None
    carryover_days: int | None = None
    approval: ApprovalMode = "admin"
    paid: bool = True
    exclude_holidays: bool = True


@dataclass
class PolicyCreatePerWorked:
    company_id: str
    name: str
    category: str
    effective_start: date
    earn_minutes: int
    per_worked_minutes: int
    allow_negative_floor: int = 0
    approval: ApprovalMode = "admin"
    paid: bool = True
    exclude_holidays: bool = True


@dataclass
class PolicyPublishPerTime:
    policy_id: str
    effective_start: date
    amount_minutes: int
    period: Period = "yearly"
    proration: bool = True
    allow_negative_floor: int = 0
    carryover_cap: int | None = None
    carryover_days: int | None = None
    approval: ApprovalMode = "admin"
    paid: bool = True
    exclude_holidays: bool = True


@dataclass
class PolicyAssign:
    employee_id: str
    policy_id: str
    effective_start: date
    effective_end: date | None = None


@dataclass
class RequestSubmitFull:
    employee_id: str
    category: str
    start_date: date
    end_date: date | None = None
    reason: str = ""


@dataclass
class RequestSubmitPartial:
    employee_id: str
    category: str
    date: date
    start_minute: int
    end_minute: int
    reason: str = ""


@dataclass
class RequestApprove:
    request_id: str
    approver_id: str


@dataclass
class RequestDeny:
    request_id: str
    approver_id: str


@dataclass
class RequestCancel:
    request_id: str


@dataclass
class AccrualRun:
    as_of: date


@dataclass
class AccrualCarryover:
    employee_id: str
    category: str
    source_year: int


@dataclass
class PayrollProcess:
    employee_id: str
    category: str
    worked: int
    period_end: date
    event_id: str


@dataclass
class BalanceShow:
    employee_id: str
    category: str
    as_of: date | None = None


@dataclass
class Companies:
    pass


@dataclass
class Employees:
    pass


@dataclass
class Holidays:
    pass


@dataclass
class Policies:
    pass


@dataclass
class Versions:
    pass


@dataclass
class Assignments:
    pass


@dataclass
class Requests:
    pass


@dataclass
class Grants:
    pass


@dataclass
class Consumptions:
    pass


Command = (
    Init
    | Demo
    | CompanyAdd
    | EmployeeAdd
    | HolidayAdd
    | PolicyCreateUnlimited
    | PolicyCreatePerTime
    | PolicyCreatePerWorked
    | PolicyPublishPerTime
    | PolicyAssign
    | RequestSubmitFull
    | RequestSubmitPartial
    | RequestApprove
    | RequestDeny
    | RequestCancel
    | AccrualRun
    | AccrualCarryover
    | PayrollProcess
    | BalanceShow
    | Companies
    | Employees
    | Holidays
    | Policies
    | Versions
    | Assignments
    | Requests
    | Grants
    | Consumptions
)


# ──────────────────────────────────────────────────────────────────────────────
# 12. DISPATCH  (Command → Domain method)
# ──────────────────────────────────────────────────────────────────────────────
def _neg(floor: int) -> NegBalance:
    return Allow(floor) if floor > 0 else Disallow()


def _co(cap: int | None, days: int | None) -> CarryoverRule:
    return Carryover(cap, days) if (cap or days) else NoCarryover()


def execute(cmd: Command, d: Domain):
    store = d.store
    match cmd:
        case Init(reset=r):
            store.init(reset=r)
            return {"initialized": True, "reset": r}
        case Demo():
            return _seed_demo(d)

        case CompanyAdd(id=i, name=n):
            return d.org.add_company(i, n)
        case EmployeeAdd(id=i, company_id=c, name=n, joined_on=j, minutes_per_day=mpd):
            return d.org.add_employee(i, c, n, j, mpd)
        case HolidayAdd(company_id=c, date=dt, name=n):
            return d.org.add_holiday(c, dt, n)

        case PolicyCreateUnlimited(company_id=c, name=n, category=cat, effective_start=es, approval=ap, paid=p, exclude_holidays=xh):
            return d.policies.create(c, n, cat, PolicyBody(Unlimited(), Disallow(), NoCarryover(), ap, p, xh), es)
        case PolicyCreatePerTime(
            company_id=c,
            name=n,
            category=cat,
            effective_start=es,
            amount_minutes=a,
            period=p,
            proration=pr,
            allow_negative_floor=nf,
            carryover_cap=cc,
            carryover_days=cd,
            approval=ap,
            paid=pd,
            exclude_holidays=xh,
        ):
            return d.policies.create(c, n, cat, PolicyBody(PerTime(a, p, pr), _neg(nf), _co(cc, cd), ap, pd, xh), es)
        case PolicyCreatePerWorked(
            company_id=c,
            name=n,
            category=cat,
            effective_start=es,
            earn_minutes=e,
            per_worked_minutes=pw,
            allow_negative_floor=nf,
            approval=ap,
            paid=pd,
            exclude_holidays=xh,
        ):
            return d.policies.create(c, n, cat, PolicyBody(PerWorked(e, pw), _neg(nf), NoCarryover(), ap, pd, xh), es)

        case PolicyPublishPerTime(
            policy_id=pid,
            effective_start=es,
            amount_minutes=a,
            period=p,
            proration=pr,
            allow_negative_floor=nf,
            carryover_cap=cc,
            carryover_days=cd,
            approval=ap,
            paid=pd,
            exclude_holidays=xh,
        ):
            return d.policies.publish(pid, PolicyBody(PerTime(a, p, pr), _neg(nf), _co(cc, cd), ap, pd, xh), es)

        case PolicyAssign(employee_id=e, policy_id=p, effective_start=es, effective_end=ee):
            return d.policies.assign(e, p, es, ee)

        case RequestSubmitFull(employee_id=e, category=c, start_date=s, end_date=ed, reason=r):
            return d.requests.submit(e, c, FullDays(s, ed or s), r)
        case RequestSubmitPartial(employee_id=e, category=c, date=dt, start_minute=sm, end_minute=em, reason=r):
            return d.requests.submit(e, c, PartialDay(dt, sm, em), r)

        case RequestApprove(request_id=r, approver_id=a):
            return d.requests.approve(r, a)
        case RequestDeny(request_id=r, approver_id=a):
            return d.requests.deny(r, a)
        case RequestCancel(request_id=r):
            return d.requests.cancel(r)

        case AccrualRun(as_of=a):
            return d.ledger.run_accrual(a)
        case AccrualCarryover(employee_id=e, category=c, source_year=y):
            return d.ledger.apply_carryover(e, c, y)
        case PayrollProcess(employee_id=e, category=c, worked=w, period_end=pe, event_id=ev):
            return d.ledger.process_payroll(e, c, w, pe, ev)
        case BalanceShow(employee_id=e, category=c, as_of=a):
            return d.ledger.balance(e, c, a)

        case Companies():
            return store.load("companies")
        case Employees():
            return store.load("employees")
        case Holidays():
            return store.load("holidays")
        case Policies():
            return store.load("policies")
        case Versions():
            return store.load("policy_versions")
        case Assignments():
            return store.load("assignments")
        case Requests():
            return store.load("requests")
        case Grants():
            return store.load("grants")
        case Consumptions():
            return store.load("consumptions")


# ──────────────────────────────────────────────────────────────────────────────
# 13. DEMO  (self-contained data seeding)
# ──────────────────────────────────────────────────────────────────────────────
def _seed_demo(d: Domain) -> dict:
    d.store.init(reset=True)
    d.org.add_company("warp", "Warp")
    d.org.add_employee("alice", "warp", "Alice", date(2024, 6, 1))
    d.org.add_employee("bob", "warp", "Bob", date(2024, 1, 15))
    d.org.add_holiday("warp", date(2026, 1, 1), "New Year")
    d.org.add_holiday("warp", date(2026, 7, 4), "Independence Day")

    vac = d.policies.create(
        "warp",
        "Vacation",
        "vacation",
        PolicyBody(PerTime(9600, "yearly", True), Disallow(), Carryover(2400, 90), "auto", True, True),
        date(2025, 1, 1),
    )
    sick = d.policies.create(
        "warp", "Sick", "sick", PolicyBody(PerWorked(60, 1800), Allow(960), NoCarryover(), "auto", True, False), date(2025, 1, 1)
    )
    d.policies.create("warp", "Flex", "flex", PolicyBody(Unlimited(), Disallow(), NoCarryover(), "admin", True, False), date(2025, 1, 1))

    for emp in ("alice", "bob"):
        d.policies.assign(emp, vac.policy_id, date(2025, 1, 1))
        d.policies.assign(emp, sick.policy_id, date(2025, 1, 1))

    d.ledger.run_accrual(date(2026, 1, 1))
    d.requests.submit("alice", "vacation", FullDays(date(2026, 7, 6), date(2026, 7, 10)), "summer")
    return {"seeded": True}


# ──────────────────────────────────────────────────────────────────────────────
# 14. CLI  (tyro derives flags + subcommands; JSON or pretty output)
# ──────────────────────────────────────────────────────────────────────────────
def main(
    cmd: Command, /, store_path: Path = Path("./data/state.json"), format: Literal["json", "pretty"] = "json", json_sidecar: bool = False
) -> None:
    store = Store.open(store_path)
    d = Domain.from_store(store)
    cmd_name = type(cmd).__name__
    try:
        result = execute(cmd, d)
    except DomainError as e:
        _emit_err(cmd_name, e, format, json_sidecar)
        sys.exit(2)
    store.flush()
    _emit_ok(cmd_name, result, format, json_sidecar, store)


def _json_ok(cmd: str, value) -> str:
    return json.dumps(
        {"ok": True, "command": cmd, "data": to_dict(value) if value is not None else None, "meta": {"v": _VERSION}}, default=str, indent=2
    )


def _json_err(cmd: str, e: DomainError) -> str:
    return json.dumps(
        {"ok": False, "command": cmd, "error": {"code": e.code, "message": str(e), "details": e.details}}, default=str, indent=2
    )


def _emit_ok(cmd: str, value, fmt: str, sidecar: bool, store: Store) -> None:
    j = _json_ok(cmd, value)
    if fmt == "pretty":
        print(render_pretty(cmd, value, store.snapshot()))
        if sidecar:
            print(j, file=sys.stderr)
    else:
        print(j)


def _emit_err(cmd: str, e: DomainError, fmt: str, sidecar: bool) -> None:
    j = _json_err(cmd, e)
    if fmt == "pretty":
        print(render_pretty_error(cmd, e))
        if sidecar:
            print(j, file=sys.stderr)
    else:
        print(j)


# ──────────────────────────────────────────────────────────────────────────────
# 15. PRETTY RENDER — ANSI + unicode tables for cinematic terminal display
# ──────────────────────────────────────────────────────────────────────────────

_RESET = "\x1b[0m"
_SGR = {
    "bold": "\x1b[1m",
    "dim": "\x1b[2m",
    "red": "\x1b[31m",
    "green": "\x1b[32m",
    "yellow": "\x1b[33m",
    "blue": "\x1b[34m",
    "magenta": "\x1b[35m",
    "cyan": "\x1b[36m",
    "white": "\x1b[37m",
    "gray": "\x1b[90m",
}
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _c(style: str, text) -> str:
    return f"{_SGR[style]}{text}{_RESET}"


def _vlen(s: str) -> int:
    return len(_ANSI_RE.sub("", s))


def _pad(s: str, w: int, align: str = "<") -> str:
    diff = w - _vlen(s)
    if diff <= 0:
        return s
    if align == ">":
        return " " * diff + s
    if align == "^":
        lp = diff // 2
        return " " * lp + s + " " * (diff - lp)
    return s + " " * diff


def _hrs(m: int) -> str:
    neg = m < 0
    m = abs(m)
    h, mm = divmod(m, 60)
    s = f"{h}h" if mm == 0 else f"{h}h{mm:02d}"
    return ("-" + s) if neg else s


def _sid(id_: str, n: int = 14) -> str:
    return id_ if len(id_) <= n else id_[: n - 1] + "…"


def _dt(ts) -> str:
    if ts is None:
        return "—"
    if isinstance(ts, datetime):
        return ts.strftime("%Y-%m-%d %H:%M")
    return str(ts)[:16]


def _interval(iv: Interval) -> str:
    match iv:
        case FullDays(start=s, end=e):
            return f"{s.isoformat()} → {e.isoformat()}"
        case PartialDay(date=d, start_minute=sm, end_minute=em):
            return f"{d.isoformat()}  {sm // 60:02d}:{sm % 60:02d}–{em // 60:02d}:{em % 60:02d}"


def _chip(status) -> str:
    match status:
        case Pending():
            return _c("yellow", "⏸ Pending")
        case Approved():
            return _c("green", "✓ Approved")
        case Denied():
            return _c("red", "✗ Denied")
        case Cancelled():
            return _c("gray", "○ Cancelled")
        case Reserved():
            return _c("yellow", "◌ Reserved")
        case Committed():
            return _c("green", "● Committed")
        case Released():
            return _c("gray", "○ Released")
    return str(type(status).__name__)


def _source_badge(src: GrantSource) -> str:
    match src:
        case AccruedGrant():
            return _c("blue", "◆ Accrued")
        case PayrollGrant():
            return _c("magenta", "◆ Payroll")
        case CarriedGrant():
            return _c("cyan", "◆ Carried")


def _table(headers: list[str], rows: list[list[str]], aligns: list[str] | None = None) -> str:
    if not rows:
        bar = _c("gray", "┌" + "─" * (sum(_vlen(h) for h in headers) + 3 * len(headers) + 1) + "┐")
        return bar + "\n" + _c("dim", "  (no rows)")
    aligns = aligns or ["<"] * len(headers)
    widths = [_vlen(h) for h in headers]
    for r in rows:
        for i, cell in enumerate(r):
            w = _vlen(str(cell))
            if w > widths[i]:
                widths[i] = w

    def line(l, m, r):
        return _c("gray", l + m.join("─" * (w + 2) for w in widths) + r)

    def row(cells, bold=False):
        parts = []
        for i, c in enumerate(cells):
            s = _pad(str(c), widths[i], aligns[i])
            if bold:
                s = _c("bold", s)
            parts.append(" " + s + " ")
        return _c("gray", "│") + _c("gray", "│").join(parts) + _c("gray", "│")

    out = [line("┌", "┬", "┐"), row(headers, bold=True), line("├", "┼", "┤")]
    for r in rows:
        out.append(row(r))
    out.append(line("└", "┴", "┘"))
    return "\n".join(out)


def _card(title: str, rows: list[str], width: int = 72) -> str:
    t = f" {_c('bold', title)} "
    top = "╭─" + t + "─" * max(1, width - 3 - _vlen(t)) + "╮"
    bot = "╰" + "─" * (width - 2) + "╯"
    sep = "├" + "─" * (width - 2) + "┤"
    inner = width - 4
    out = [_c("gray", top)]
    for r in rows:
        if r == "---":
            out.append(_c("gray", sep))
        else:
            out.append(_c("gray", "│ ") + _pad(r, inner) + _c("gray", " │"))
    out.append(_c("gray", bot))
    return "\n".join(out)


def _bar(value: int, total: int, width: int = 22, color: str = "green") -> str:
    if total <= 0:
        return _c("gray", "░" * width)
    filled = max(0, min(width, round(width * value / total)))
    return _c(color, "█" * filled) + _c("gray", "░" * (width - filled))


# ── per-command renderers ───────────────────────────────────────────────────
def _r_policies(ps: tuple[Policy, ...]) -> str:
    rows = [[_c("gray", _sid(p.id)), _c("bold", p.name), p.category] for p in ps]
    tbl = _table(["ID", "NAME", "CATEGORY"], rows)
    return tbl + "\n" + _c("dim", f"  {len(ps)} polic{'y' if len(ps) == 1 else 'ies'}")


def _r_companies(cs: tuple[Company, ...]) -> str:
    rows = [[_c("gray", c.id), _c("bold", c.name)] for c in cs]
    return _table(["ID", "NAME"], rows)


def _r_employees(es: tuple[Employee, ...]) -> str:
    day_names = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
    rows = [
        [
            _c("gray", _sid(e.id)),
            _c("bold", e.name),
            e.company_id,
            e.joined_on.isoformat(),
            _c("cyan", f"{e.minutes_per_day // 60}h/day"),
            "·".join(day_names[d] for d in e.working_days),
        ]
        for e in es
    ]
    return _table(["ID", "NAME", "COMPANY", "JOINED", "HOURS", "DAYS"], rows)


def _r_holidays(hs: tuple[Holiday, ...]) -> str:
    rows = [[h.company_id, h.date.isoformat(), _c("bold", h.name)] for h in hs]
    return _table(["COMPANY", "DATE", "NAME"], rows)


def _r_assignments(asn: tuple[Assignment, ...], snap: Snapshot) -> str:
    by_pol = {p.id: p for p in snap.policies}
    rows = [
        [
            _c("gray", a.employee_id),
            _c("bold", by_pol[a.policy_id].name if a.policy_id in by_pol else _sid(a.policy_id)),
            a.effective_start.isoformat(),
            a.effective_end.isoformat() if a.effective_end else _c("gray", "ongoing"),
        ]
        for a in asn
    ]
    return _table(["EMPLOYEE", "POLICY", "EFFECTIVE", "ENDS"], rows)


def _r_grants(gs: tuple[Grant, ...]) -> str:
    rows = [
        [
            _c("gray", _sid(g.id)),
            g.employee_id,
            g.category,
            _c("bold", _hrs(g.minutes)),
            _source_badge(g.source),
            g.granted_on.isoformat(),
            g.expires_on.isoformat() if g.expires_on else _c("gray", "never"),
        ]
        for g in gs
    ]
    return _table(["GRANT", "EMPLOYEE", "CATEGORY", "AMOUNT", "SOURCE", "GRANTED", "EXPIRES"], rows, ["<", "<", "<", ">", "<", "<", "<"])


def _r_requests(rs: tuple[Request, ...]) -> str:
    rows = [
        [
            _c("gray", _sid(r.id)),
            r.employee_id,
            r.category,
            _interval(r.interval),
            _pad(_hrs(r.charged), 6, ">"),
            _chip(r.status),
            (_c("dim", r.reason) if r.reason else _c("gray", "—")),
        ]
        for r in rs
    ]
    return _table(["REQUEST", "EMPLOYEE", "CATEGORY", "INTERVAL", "CHARGE", "STATUS", "REASON"], rows, ["<", "<", "<", "<", ">", "<", "<"])


def _r_consumptions(cs: tuple[Consumption, ...]) -> str:
    rows = [
        [
            _c("gray", _sid(c.id)),
            _c("gray", _sid(c.grant_id, 12)),
            _c("gray", _sid(c.request_id, 12)),
            _c("bold", _hrs(c.minutes)),
            _chip(c.status),
        ]
        for c in cs
    ]
    return _table(["CONSUMPTION", "GRANT", "REQUEST", "AMOUNT", "STATUS"], rows, ["<", "<", "<", ">", "<"])


def _r_balance(b: Balance) -> str:
    total = b.earned or 1
    bar_line = (
        f"{_bar(b.available, total)}  {_c('bold', _hrs(b.available))}"
        f"  of  {_c('dim', _hrs(b.earned))}"
        f"  ({int(100 * b.available / total) if b.earned else 0}%)"
    )
    held = (
        f"{_c('yellow', '◌')} Reserved  {_pad(_hrs(b.reserved), 6, '>')}     {_c('green', '●')} Committed {_pad(_hrs(b.committed), 6, '>')}"
    )
    rows = [f"{_c('bold', b.employee_id)}  ·  {_c('cyan', b.category)}", "", _c("dim", "Available"), bar_line, "", held]
    return _card("Balance", rows, width=80)


def _r_versions(vs: tuple[PolicyVersion, ...], snap: Snapshot) -> str:
    by_pol = {p.id: p for p in snap.policies}

    def accrual(body: PolicyBody) -> str:
        match body.accrual:
            case Unlimited():
                return _c("cyan", "Unlimited")
            case PerTime(amount=a, period=p, proration=pr):
                tag = _c("dim", " prorate") if pr else ""
                return f"{_hrs(a)}/{p}{tag}"
            case PerWorked(earn=e, per_worked=pw):
                return f"{_hrs(e)} per {_hrs(pw)} worked"

    def neg(body: PolicyBody) -> str:
        match body.negative:
            case Disallow():
                return _c("gray", "—")
            case Allow(floor=f):
                return _c("yellow", f"−{_hrs(f)}")

    def co(body: PolicyBody) -> str:
        match body.carryover:
            case NoCarryover():
                return _c("gray", "—")
            case Carryover(cap=cap, expires_after_days=d):
                parts = [(f"{_hrs(cap)} cap" if cap else "uncapped")]
                if d:
                    parts.append(_c("dim", f"{d}d expiry"))
                return " · ".join(parts)

    def window(v: PolicyVersion) -> str:
        end = v.effective_end.isoformat() if v.effective_end else _c("gray", "ongoing")
        return f"{v.effective_start.isoformat()} → {end}"

    def appr(body: PolicyBody) -> str:
        return _c("green", "auto") if body.approval == "auto" else _c("yellow", "admin")

    rows = [
        [
            _c("bold", f"v{v.version}"),
            by_pol[v.policy_id].name if v.policy_id in by_pol else _sid(v.policy_id),
            accrual(v.body),
            neg(v.body),
            co(v.body),
            appr(v.body),
            window(v),
        ]
        for v in vs
    ]
    return _table(["VER", "POLICY", "ACCRUAL", "NEG", "CARRYOVER", "APPR", "EFFECTIVE"], rows)


def _r_request_receipt(title: str, r: Request) -> str:
    rows = [
        f"{_c('gray', r.id)}",
        "",
        f"{_c('bold', r.employee_id)}  ·  {_c('cyan', r.category)}",
        f"{_interval(r.interval)}   {_c('bold', _hrs(r.charged))}",
        "",
        f"Status   {_chip(r.status)}",
    ]
    if r.reason:
        rows.insert(-2, f"Reason   {_c('dim', r.reason)}")
    if isinstance(r.status, (Approved, Denied)):
        rows.append(f"By       {r.status.approver}  at  {_dt(r.status.at)}")
    return _card(title, rows, width=80)


def _r_grant_receipt(title: str, g: Grant) -> str:
    rows = [
        _c("gray", g.id),
        "",
        f"{_c('bold', g.employee_id)}  ·  {_c('cyan', g.category)}",
        f"Amount   {_c('bold', _hrs(g.minutes))}",
        f"Source   {_source_badge(g.source)}",
        f"Granted  {g.granted_on.isoformat()}",
        f"Expires  {g.expires_on.isoformat() if g.expires_on else _c('gray', 'never')}",
    ]
    return _card(title, rows, width=80)


def _r_accrual_run(gs: tuple[Grant, ...]) -> str:
    if not gs:
        return _card("Accrual", [_c("dim", "No new grants for this date.")], width=80)
    return _c("dim", f"  {len(gs)} new grant{'' if len(gs) == 1 else 's'} created") + "\n" + _r_grants(gs)


def _r_carryover(g: Grant | None) -> str:
    if g is None:
        return _card("Carryover", [_c("dim", "No carryover applicable.")], width=80)
    return _r_grant_receipt("Carryover Grant", g)


def _r_created(title: str, obj) -> str:
    fields = []
    for f in dir(obj):
        if f.startswith("_"):
            continue
        v = getattr(obj, f, None)
        if callable(v) or isinstance(v, tuple) or v is None:
            continue
        if f == "id":
            fields.insert(0, f"ID      {_c('gray', v)}")
        elif f == "name":
            fields.append(f"Name    {_c('bold', v)}")
        elif isinstance(v, date):
            fields.append(f"{f:8s}{v.isoformat()}")
        elif isinstance(v, (int, str)):
            fields.append(f"{f:8s}{v}")
    return _card(title, fields, width=72)


def _r_init(value) -> str:
    reset = bool(value.get("reset")) if isinstance(value, dict) else False
    rows = [_c("bold", "Store initialized"), "", f"Reset   {_c('green', 'yes') if reset else _c('gray', 'no')}"]
    return _card("Init", rows, width=60)


def render_pretty_error(cmd: str, e: DomainError) -> str:
    return _card(f"Error  ·  {e.code}", [_c("dim", f"$ {cmd}"), "", _c("red", str(e))], width=80)


_RENDERERS: dict[str, object] = {
    "Init": lambda v, s: _r_init(v),
    "Demo": lambda v, s: _card("Demo", [_c("bold", "Demo seeded.")], width=60),
    "Companies": lambda v, s: _r_companies(v),
    "Employees": lambda v, s: _r_employees(v),
    "Holidays": lambda v, s: _r_holidays(v),
    "Policies": lambda v, s: _r_policies(v),
    "Versions": lambda v, s: _r_versions(v, s),
    "Assignments": lambda v, s: _r_assignments(v, s),
    "Requests": lambda v, s: _r_requests(v),
    "Grants": lambda v, s: _r_grants(v),
    "Consumptions": lambda v, s: _r_consumptions(v),
    "BalanceShow": lambda v, s: _r_balance(v),
    "RequestSubmitFull": lambda v, s: _r_request_receipt("Request Submitted", v),
    "RequestSubmitPartial": lambda v, s: _r_request_receipt("Request Submitted", v),
    "RequestApprove": lambda v, s: _r_request_receipt("Request Approved", v),
    "RequestDeny": lambda v, s: _r_request_receipt("Request Denied", v),
    "RequestCancel": lambda v, s: _r_request_receipt("Request Cancelled", v),
    "AccrualRun": lambda v, s: _r_accrual_run(v),
    "AccrualCarryover": lambda v, s: _r_carryover(v),
    "PayrollProcess": lambda v, s: _r_grant_receipt("Payroll Grant", v),
    "CompanyAdd": lambda v, s: _r_created("Company Added", v),
    "EmployeeAdd": lambda v, s: _r_created("Employee Added", v),
    "HolidayAdd": lambda v, s: _r_created("Holiday Added", v),
    "PolicyCreateUnlimited": lambda v, s: _r_created("Policy Created (v1)", v),
    "PolicyCreatePerTime": lambda v, s: _r_created("Policy Created (v1)", v),
    "PolicyCreatePerWorked": lambda v, s: _r_created("Policy Created (v1)", v),
    "PolicyAssign": lambda v, s: _r_created("Policy Assigned", v),
}


def render_pretty(cmd: str, value, snap: Snapshot) -> str:
    if r := _RENDERERS.get(cmd):
        return r(value, snap)
    return _card(cmd, [_c("dim", "(no renderer — falling back)"), str(value)], width=80)


# ──────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    tyro.cli(main, config=(tyro.conf.OmitSubcommandPrefixes,))
