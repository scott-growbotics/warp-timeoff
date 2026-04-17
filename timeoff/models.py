"""Domain types — ADTs, records, Snapshot, errors, Ledger."""

from __future__ import annotations
from datetime import date, datetime
from typing import Literal, NewType
from dataclasses import dataclass


# ── Aliases ───────────────────────────────────────────────────────────────────
Minutes = int  # All time quantities are in minutes for uniform arithmetic

# Nominal str brands — distinguish tenant/entity keys and cross-record references.
CompanyId = NewType("CompanyId", str)
EmployeeId = NewType("EmployeeId", str)
PolicyId = NewType("PolicyId", str)
PolicyVersionId = NewType("PolicyVersionId", str)
HolidayId = NewType("HolidayId", str)
AssignmentId = NewType("AssignmentId", str)
RequestId = NewType("RequestId", str)
GrantId = NewType("GrantId", str)
ConsumptionId = NewType("ConsumptionId", str)
Category = NewType("Category", str)
PayrollEventId = NewType("PayrollEventId", str)
Period = Literal["weekly", "monthly", "quarterly", "yearly"]
ApprovalMode = Literal["auto", "admin"]  # auto = self-service; admin = manager must approve
VERSION = "0.4.0"


# ── Interval ADT ─────────────────────────────────────────────────────────────
# Represents the time span an employee wants to take off.


@dataclass
class FullDays:
    """Inclusive date range; each working day is charged at the employee's minutes_per_day."""
    start: date
    end: date


@dataclass
class PartialDay:
    """Single day with a clock-time window; charged as (end_minute - start_minute)."""
    date: date
    start_minute: int
    end_minute: int


Interval = FullDays | PartialDay


# ── Accrual ADT ───────────────────────────────────────────────────────────────
# Governs how an employee earns time off under a given policy version.


@dataclass
class Unlimited:
    """No tracking needed — employee can take any amount; no grants or consumptions created."""


@dataclass
class PerTime:
    """Fixed grant per calendar period (e.g. 160h/year), optionally prorated for new hires."""
    amount: int
    period: Period
    proration: bool = True


@dataclass
class PerWorked:
    """Earn `earn` minutes for every `per_worked` minutes of work (e.g. 1h per 24h worked)."""
    earn: int
    per_worked: int


Accrual = Unlimited | PerTime | PerWorked


# ── NegBalance ADT ────────────────────────────────────────────────────────────
# Controls whether a request can overdraw the balance.


@dataclass
class Disallow:
    """Balance must stay >= 0; request rejected if it would go negative."""


@dataclass
class Allow:
    """Balance may go negative down to -floor minutes (e.g. Allow(480) means floor of -8h)."""
    floor: int


NegBalance = Disallow | Allow


# ── CarryoverRule ADT ─────────────────────────────────────────────────────────
# Determines what happens to unused balance at year-end.


@dataclass
class NoCarryover:
    """Unused balance is forfeited; a fresh grant is issued each new period."""


@dataclass
class Carryover:
    """Unused balance rolls over, optionally capped and/or set to expire after N days."""
    cap: int | None
    expires_after_days: int | None


CarryoverRule = NoCarryover | Carryover


# ── GrantSource ADT ───────────────────────────────────────────────────────────
# Records why a Grant was created — forms the audit trail.


@dataclass
class AccruedGrant:
    """Created by a scheduled accrual run (e.g. Jan 1 yearly grant)."""
    policy_version_id: PolicyVersionId
    period_start: date
    period_end: date


@dataclass
class PayrollGrant:
    """Created when payroll is processed; amount is proportional to hours worked."""
    policy_version_id: PolicyVersionId
    event_id: PayrollEventId  # Idempotency key — processing the same event twice is rejected.
    worked: int


@dataclass
class CarriedGrant:
    """Created at year-end carryover; links back to the prior year for audits."""
    source_year: int
    prior_grant_id: GrantId


GrantSource = AccruedGrant | PayrollGrant | CarriedGrant


# ── ConsumptionStatus ADT ─────────────────────────────────────────────────────
# Tracks the lifecycle of minutes drawn against a grant.


@dataclass
class Reserved:
    """Pending approval — minutes are held but not yet debited."""


@dataclass
class Committed:
    """Approved — minutes are permanently consumed."""
    at: datetime


@dataclass
class Released:
    """Denied or cancelled — held minutes were freed back to the balance."""
    at: datetime


ConsumptionStatus = Reserved | Committed | Released


# ── Lifecycle ADT ─────────────────────────────────────────────────────────────
# Tracks the approval state of a time-off Request.


@dataclass
class Pending:
    """Submitted and awaiting admin review."""


@dataclass
class Approved:
    """Approved by a human or auto-approved by policy."""
    approver: str
    at: datetime


@dataclass
class Denied:
    """Rejected by an admin; any reservation is released."""
    approver: str
    at: datetime


@dataclass
class Cancelled:
    """Withdrawn by the employee; any reservation is released."""
    at: datetime


Lifecycle = Pending | Approved | Denied | Cancelled


# ── Decision ADT ──────────────────────────────────────────────────────────────
# Input to the transition function; determines the next Lifecycle state.


@dataclass
class Approve:
    """Approve a pending request."""
    approver: str


@dataclass
class Deny:
    """Deny a pending request."""
    approver: str


@dataclass
class Cancel:
    """Employee withdraws the request; no approver needed."""


Decision = Approve | Deny | Cancel


# ── Records ───────────────────────────────────────────────────────────────────


@dataclass
class Company:
    """Top-level tenant; all policies, employees, and holidays belong to a company."""
    id: CompanyId
    name: str


@dataclass
class Employee:
    """Person who takes time off; work schedule drives how days are charged."""
    id: EmployeeId
    company_id: CompanyId
    name: str
    joined_on: date  # Used to prorate grants for mid-period hires.
    minutes_per_day: int = 480  # 8h default; part-timers set this lower.
    working_days: tuple[int, ...] = (0, 1, 2, 3, 4)  # Mon–Fri by default (weekday() indices).


@dataclass
class Holiday:
    """Company-specific non-working days; excluded from full-day interval charging."""
    id: HolidayId
    company_id: CompanyId
    date: date
    name: str


@dataclass
class Policy:
    """Named time-off category (Vacation, Sick, Flex…) owned by a company."""
    id: PolicyId
    company_id: CompanyId
    name: str
    category: Category  # Matches the category field on requests and grants.


@dataclass
class PolicyBody:
    """The rules that govern a policy version — immutable once published."""
    accrual: Accrual
    negative: NegBalance
    carryover: CarryoverRule
    approval: ApprovalMode
    paid: bool  # Paid leave counts toward compensation; unpaid does not.
    exclude_holidays: bool  # If True, company holidays are free days within requests.


@dataclass
class PolicyVersion:
    """Snapshot of a policy's rules for a specific date range; prior versions are preserved."""
    id: PolicyVersionId
    policy_id: PolicyId
    version: int
    effective_start: date
    effective_end: date | None  # None = currently active.
    body: PolicyBody
    created_at: datetime


@dataclass
class Assignment:
    """Links an employee to a policy for a date range; determines which rules apply."""
    id: AssignmentId
    employee_id: EmployeeId
    policy_id: PolicyId
    effective_start: date
    effective_end: date | None = None


@dataclass
class Grant:
    """A credit of minutes added to an employee's balance; the source explains why."""
    id: GrantId
    employee_id: EmployeeId
    category: Category
    minutes: int
    source: GrantSource
    granted_on: date
    expires_on: date | None  # None = never expires.


@dataclass
class Consumption:
    """Minutes drawn against a grant when a request is submitted or approved."""
    id: ConsumptionId
    grant_id: GrantId
    request_id: RequestId
    minutes: int
    status: ConsumptionStatus
    at: datetime


@dataclass
class Request:
    """A time-off request submitted by an employee; drives consumption lifecycle."""
    id: RequestId
    employee_id: EmployeeId
    policy_version_id: PolicyVersionId  # Pinned at submit time so rule changes don't affect old requests.
    category: Category
    interval: Interval
    charged: int  # Pre-computed minutes; stored so re-computation isn't needed on approve.
    status: Lifecycle
    reason: str
    submitted_at: datetime


@dataclass
class Balance:
    """Derived view of an employee's time-off position at a point in time."""
    employee_id: EmployeeId
    category: Category
    earned: int  # Sum of live (non-expired) grant minutes.
    reserved: int  # Held pending approval; not yet deducted.
    committed: int  # Permanently consumed by approved requests.
    available: int  # earned - reserved - committed.


@dataclass
class Snapshot:
    """Complete append-only state; all queries read from this, all mutations replace it."""
    companies: tuple[Company, ...] = ()
    employees: tuple[Employee, ...] = ()
    holidays: tuple[Holiday, ...] = ()
    policies: tuple[Policy, ...] = ()
    policy_versions: tuple[PolicyVersion, ...] = ()
    assignments: tuple[Assignment, ...] = ()
    requests: tuple[Request, ...] = ()
    grants: tuple[Grant, ...] = ()
    consumptions: tuple[Consumption, ...] = ()


# ── Errors ────────────────────────────────────────────────────────────────────

_ERR: dict[str, str] = {
    "insufficient_balance": "{employee_id} has {available} min available (floor {floor}); needs {requested}",
    "no_active_policy": "no active {category} policy for {employee_id} on {as_of}",
    "invalid_interval": "invalid interval: {why}",
    "invalid_transition": "cannot {decision} a {current} request",
    "duplicate_event": "event '{event_id}' already processed",
    "accrual_mismatch": "expected {expected} accrual, got {actual}",
    "accrual_not_applicable": "{accrual_type} accrual does not carry a time grant",
    "already_accrued": "grant already exists for this period",
    "assignment_overlap": "employee {employee_id} already has an active assignment for policy {policy_id}",
    "carryover_not_configured": "policy {policy_version_id} has no carryover rule",
    "no_carryover_balance": "{employee_id} has no available {category} balance to carry over",
    "not_found": "{kind} '{id}' not found",
}


class DomainError(Exception):
    def __init__(self, code: str, **details):
        self.code, self.details = code, details
        super().__init__(_ERR[code].format(**details))


# ── Ledger ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Ledger:
    """In-memory view of all grants and consumptions for one (employee, category) pair."""
    employee_id: EmployeeId
    category: Category
    grants: tuple[Grant, ...]
    consumptions: tuple[Consumption, ...]

    def live_grants(self, as_of: date) -> list[Grant]:
        return [g for g in self.grants if g.expires_on is None or g.expires_on >= as_of]

    def remaining(self, g: Grant) -> int:
        # Released consumptions don't count — those minutes were freed back to the balance.
        used = sum(c.minutes for c in self.consumptions if c.grant_id == g.id and not isinstance(c.status, Released))
        return g.minutes - used
