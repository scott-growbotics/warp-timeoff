"""Wiring — commands, dispatch, demo, entry point."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import tyro
from pydantic import TypeAdapter

from .models import (
    VERSION,
    Allow,
    ApprovalMode,
    Carryover,
    Category,
    CompanyId,
    Disallow,
    DomainError,
    EmployeeId,
    FullDays,
    NoCarryover,
    PartialDay,
    PayrollEventId,
    Period,
    PerTime,
    PerWorked,
    PolicyBody,
    PolicyId,
    RequestId,
    Unlimited,
)
from .infra import Store, Domain
from .render import render_pretty, render_pretty_error


# ── Command ADTs — vocabulary matches models / ARCHITECTURE (nested unions) ───


@dataclass
class Init:
    """Reset the store to empty state (use --reset to wipe existing data)."""
    reset: bool = False


@dataclass
class Demo:
    """Seed a realistic company, employees, policies, accruals, and a vacation request."""


@dataclass
class AddCompany:
    """Register a company tenant; policies and employees belong to a company."""
    id: CompanyId
    name: str


@dataclass
class AddEmployee:
    """Add an employee; joined_on drives proration for mid-period hires."""
    id: EmployeeId
    company_id: CompanyId
    name: str
    joined_on: date
    minutes_per_day: int = 480  # Override for part-timers.


@dataclass
class AddHoliday:
    """Add a company holiday; may be excluded from charged minutes per policy."""
    company_id: CompanyId
    date: date
    name: str


OrganizationOp = AddCompany | AddEmployee | AddHoliday


@dataclass
class Organization:
    """Company, employee, and holiday maintenance."""
    inner: OrganizationOp


@dataclass
class CreateUnlimited:
    """Create a policy with unlimited accrual (approval-only; no balance grants)."""
    company_id: CompanyId
    name: str
    category: Category
    effective_start: date
    approval: ApprovalMode = "admin"
    paid: bool = True
    exclude_holidays: bool = True


@dataclass
class CreatePerTime:
    """Create a calendar-based accrual policy (e.g. yearly grant, prorated for new hires)."""
    company_id: CompanyId
    name: str
    category: Category
    effective_start: date
    amount_minutes: int
    period: Period = "yearly"
    proration: bool = True
    allow_negative_floor: int = 0  # 0 = no overdraft; positive = floor in minutes.
    carryover_cap: int | None = None
    carryover_days: int | None = None
    approval: ApprovalMode = "admin"
    paid: bool = True
    exclude_holidays: bool = True


@dataclass
class CreatePerWorked:
    """Create a worked-hours accrual policy (earn rate per minutes worked)."""
    company_id: CompanyId
    name: str
    category: Category
    effective_start: date
    earn_minutes: int
    per_worked_minutes: int
    allow_negative_floor: int = 0
    approval: ApprovalMode = "admin"
    paid: bool = True
    exclude_holidays: bool = True


@dataclass
class PublishPerTime:
    """Publish a new policy version (closes the current open version)."""
    policy_id: PolicyId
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
class AssignPolicy:
    """Create an Assignment linking an employee to a policy over a date range."""
    employee_id: EmployeeId
    policy_id: PolicyId
    effective_start: date
    effective_end: date | None = None


PolicyOp = CreateUnlimited | CreatePerTime | CreatePerWorked | PublishPerTime | AssignPolicy


@dataclass
class Policy:
    """Policy and policy-version lifecycle (create, publish, assign)."""
    inner: PolicyOp


@dataclass
class SubmitFullDays:
    """Submit a Request for full day(s); end_date defaults to start_date if omitted."""
    employee_id: EmployeeId
    category: Category
    start_date: date
    end_date: date | None = None
    reason: str = ""


@dataclass
class SubmitPartialDay:
    """Submit a Request for a partial day (clock-time window)."""
    employee_id: EmployeeId
    category: Category
    date: date
    start_minute: int
    end_minute: int
    reason: str = ""


@dataclass
class ApproveRequest:
    """Approve a pending Request (consumption becomes committed)."""
    request_id: RequestId
    approver_id: str


@dataclass
class DenyRequest:
    """Deny a pending Request (releases reserved minutes)."""
    request_id: RequestId
    approver_id: str


@dataclass
class CancelRequest:
    """Cancel a pending Request (releases reserved minutes)."""
    request_id: RequestId


RequestOp = SubmitFullDays | SubmitPartialDay | ApproveRequest | DenyRequest | CancelRequest


@dataclass
class Request:
    """Request submission and approval workflow."""
    inner: RequestOp


@dataclass
class RunAccrual:
    """Post Grant accruals for active Assignments as of a date."""
    as_of: date


@dataclass
class ApplyCarryover:
    """Apply year-end carryover Grant for one employee and category."""
    employee_id: EmployeeId
    category: Category
    source_year: int


@dataclass
class ProcessPayroll:
    """Record payroll and create a payroll Grant (idempotent on event_id)."""
    employee_id: EmployeeId
    category: Category
    worked: int
    period_end: date
    event_id: PayrollEventId


@dataclass
class ShowBalance:
    """Show Balance components (earned, reserved, committed, available)."""
    employee_id: EmployeeId
    category: Category
    as_of: date | None = None


LedgerOp = RunAccrual | ApplyCarryover | ProcessPayroll | ShowBalance


@dataclass
class Ledger:
    """Ledger operations: accrual, carryover, payroll, balance."""
    inner: LedgerOp


StoreTable = Literal[
    "companies",
    "employees",
    "holidays",
    "policies",
    "policy_versions",
    "assignments",
    "requests",
    "grants",
    "consumptions",
]


@dataclass
class Snapshot:
    """Read a slice of persisted domain state (tables in the Store)."""
    table: StoreTable


Command = Init | Demo | Organization | Policy | Request | Ledger | Snapshot


_STORE_TABLE_TO_CMD: dict[StoreTable, str] = {
    "companies": "Companies",
    "employees": "Employees",
    "holidays": "Holidays",
    "policies": "Policies",
    "policy_versions": "PolicyVersions",
    "assignments": "Assignments",
    "requests": "Requests",
    "grants": "Grants",
    "consumptions": "Consumptions",
}


def display_command_name(cmd: Command) -> str:
    """Leaf name for JSON / pretty render."""
    match cmd:
        case Organization(inner=inner):
            return type(inner).__name__
        case Policy(inner=inner):
            return type(inner).__name__
        case Request(inner=inner):
            return type(inner).__name__
        case Ledger(inner=inner):
            return type(inner).__name__
        case Snapshot(table=t):
            return _STORE_TABLE_TO_CMD[t]
        case _:
            return type(cmd).__name__


# ── Dispatch helpers ──────────────────────────────────────────────────────────


def _neg(floor: int):
    return Allow(floor) if floor > 0 else Disallow()


def _co(cap: int | None, days: int | None):
    return Carryover(cap, days) if (cap or days) else NoCarryover()


def _exec_organization(op: OrganizationOp, d: Domain):
    match op:
        case AddCompany(id=i, name=n):
            return d.org.add_company(i, n)
        case AddEmployee(id=i, company_id=c, name=n, joined_on=j, minutes_per_day=mpd):
            return d.org.add_employee(i, c, n, j, mpd)
        case AddHoliday(company_id=c, date=dt, name=n):
            return d.org.add_holiday(c, dt, n)


def _exec_policy(op: PolicyOp, d: Domain):
    match op:
        case CreateUnlimited(company_id=c, name=n, category=cat, effective_start=es, approval=ap, paid=p, exclude_holidays=xh):
            return d.policies.create(c, n, cat, PolicyBody(Unlimited(), Disallow(), NoCarryover(), ap, p, xh), es)
        case CreatePerTime(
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
        case CreatePerWorked(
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
        case PublishPerTime(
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
        case AssignPolicy(employee_id=e, policy_id=p, effective_start=es, effective_end=ee):
            return d.policies.assign(e, p, es, ee)


def _exec_request(op: RequestOp, d: Domain):
    match op:
        case SubmitFullDays(employee_id=e, category=c, start_date=s, end_date=ed, reason=r):
            return d.requests.submit(e, c, FullDays(s, ed or s), r)
        case SubmitPartialDay(employee_id=e, category=c, date=dt, start_minute=sm, end_minute=em, reason=r):
            return d.requests.submit(e, c, PartialDay(dt, sm, em), r)
        case ApproveRequest(request_id=r, approver_id=a):
            return d.requests.approve(r, a)
        case DenyRequest(request_id=r, approver_id=a):
            return d.requests.deny(r, a)
        case CancelRequest(request_id=r):
            return d.requests.cancel(r)


def _exec_ledger(op: LedgerOp, d: Domain):
    match op:
        case RunAccrual(as_of=a):
            return d.ledger.run_accrual(a)
        case ApplyCarryover(employee_id=e, category=c, source_year=y):
            return d.ledger.apply_carryover(e, c, y)
        case ProcessPayroll(employee_id=e, category=c, worked=w, period_end=pe, event_id=ev):
            return d.ledger.process_payroll(e, c, w, pe, ev)
        case ShowBalance(employee_id=e, category=c, as_of=a):
            return d.ledger.balance(e, c, a)


# ── Dispatch ──────────────────────────────────────────────────────────────────


def execute(cmd: Command, d: Domain):
    store = d.store
    match cmd:
        case Init(reset=r):
            store.init(reset=r)
            return {"initialized": True, "reset": r}
        case Demo():
            return _seed_demo(d)
        case Organization(inner=op):
            return _exec_organization(op, d)
        case Policy(inner=op):
            return _exec_policy(op, d)
        case Request(inner=op):
            return _exec_request(op, d)
        case Ledger(inner=op):
            return _exec_ledger(op, d)
        case Snapshot(table=t):
            return store.load(t)


# ── Demo ──────────────────────────────────────────────────────────────────────


def _seed_demo(d: Domain) -> dict:
    d.store.init(reset=True)
    warp = CompanyId("warp")
    d.org.add_company(warp, "Warp")
    d.org.add_employee(EmployeeId("alice"), warp, "Alice", date(2024, 6, 1))
    d.org.add_employee(EmployeeId("bob"), warp, "Bob", date(2024, 1, 15))
    d.org.add_holiday(warp, date(2026, 1, 1), "New Year")
    d.org.add_holiday(warp, date(2026, 7, 4), "Independence Day")

    vac = d.policies.create(
        warp,
        "Vacation",
        Category("vacation"),
        PolicyBody(PerTime(9600, "yearly", True), Disallow(), Carryover(2400, 90), "auto", True, True),
        date(2025, 1, 1),
    )
    sick = d.policies.create(
        warp, "Sick", Category("sick"), PolicyBody(PerWorked(60, 1800), Allow(960), NoCarryover(), "auto", True, False), date(2025, 1, 1)
    )
    d.policies.create(warp, "Flex", Category("flex"), PolicyBody(Unlimited(), Disallow(), NoCarryover(), "admin", True, False), date(2025, 1, 1))

    for emp in ("alice", "bob"):
        eid = EmployeeId(emp)
        d.policies.assign(eid, vac.policy_id, date(2025, 1, 1))
        d.policies.assign(eid, sick.policy_id, date(2025, 1, 1))

    d.ledger.run_accrual(date(2026, 1, 1))
    d.requests.submit(EmployeeId("alice"), Category("vacation"), FullDays(date(2026, 7, 6), date(2026, 7, 10)), "summer")
    return {"seeded": True}


# ── Output ────────────────────────────────────────────────────────────────────

_VALUE_TA = TypeAdapter(object)


def _json_ok(cmd: str, value) -> str:
    data = _VALUE_TA.dump_python(value, mode="json") if value is not None else None
    return json.dumps({"ok": True, "command": cmd, "data": data, "meta": {"v": VERSION}}, default=str, indent=2)


def _json_err(cmd: str, e: DomainError) -> str:
    return json.dumps(
        {"ok": False, "command": cmd, "error": {"code": e.code, "message": str(e), "details": e.details}}, default=str, indent=2
    )


def _emit_ok(cmd: str, value, fmt: str, sidecar: bool, store: Store) -> None:
    j = _json_ok(cmd, value)
    if fmt == "pretty":
        render_pretty(cmd, value, store.snapshot())
        if sidecar:
            print(j, file=sys.stderr)
    else:
        print(j)


def _emit_err(cmd: str, e: DomainError, fmt: str, sidecar: bool) -> None:
    j = _json_err(cmd, e)
    if fmt == "pretty":
        render_pretty_error(cmd, e)
        if sidecar:
            print(j, file=sys.stderr)
    else:
        print(j)


# ── Entry point ───────────────────────────────────────────────────────────────


def main(
    cmd: Command, /, store_path: Path = Path("./data/state.json"), format: Literal["json", "pretty"] = "json", json_sidecar: bool = False
) -> None:
    store = Store.open(store_path)
    d = Domain(store)
    cmd_name = display_command_name(cmd)
    try:
        result = execute(cmd, d)
    except DomainError as e:
        _emit_err(cmd_name, e, format, json_sidecar)
        sys.exit(2)
    store.flush()
    _emit_ok(cmd_name, result, format, json_sidecar, store)


def _cli():
    tyro.cli(main, config=(tyro.conf.OmitSubcommandPrefixes,))
