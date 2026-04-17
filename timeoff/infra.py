"""Infrastructure — Store (CRUD repository), serde, services."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import get_args, get_type_hints

from pydantic import TypeAdapter

from .models import *
from .ops import *

# ── Serde ─────────────────────────────────────────────────────────────────────

# Maps each record type to its Snapshot field name, e.g. Grant → "grants".
# Derived from Snapshot's type hints (tuple[Grant, ...]) via get_args, so
# Store.save/all/update never need to know field names explicitly.
_FIELD_FOR: dict[type, str] = {get_args(hint)[0]: name for name, hint in get_type_hints(Snapshot).items()}
_SNAPSHOT_TA = TypeAdapter(Snapshot)


# ── Store (pure CRUD — domain queries live in ops.py) ─────────────────────────


class Store:
    __slots__ = ("path", "_snap")

    def __init__(self, path: Path, snap: Snapshot | None = None):
        self.path = path
        self._snap = snap or Snapshot()

    @classmethod
    def open(cls, path: Path) -> Store:
        if path.exists():
            return cls(path, _SNAPSHOT_TA.validate_json(path.read_bytes()))
        return cls(path)

    def flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(_SNAPSHOT_TA.dump_json(self._snap, indent=2))

    def snapshot(self) -> Snapshot:
        return self._snap

    def all(self, cls: type) -> tuple:
        return getattr(self._snap, _FIELD_FOR[cls])

    def load(self, key: str) -> tuple:
        return getattr(self._snap, key)

    def _put(self, cls: type, items: tuple) -> None:
        self._snap = replace(self._snap, **{_FIELD_FOR[cls]: items})

    def save(self, record) -> None:
        cls = type(record)
        self._put(cls, (*self.all(cls), record))

    def save_all(self, records) -> None:
        records = tuple(records)
        if not records:
            return
        cls = type(records[0])
        self._put(cls, (*self.all(cls), *records))

    def update(self, updated) -> None:
        cls = type(updated)
        self._put(cls, tuple(updated if x.id == updated.id else x for x in self.all(cls)))

    def transition_reserved(self, rid: RequestId, new: ConsumptionStatus) -> None:
        """Bulk-update consumption statuses for a request (Reserved → Committed/Released)."""
        self._put(
            Consumption,
            tuple(replace(c, status=new) if c.request_id == rid and isinstance(c.status, Reserved) else c for c in self.all(Consumption)),
        )

    def init(self, reset: bool = False) -> None:
        if reset:
            self._snap = Snapshot()


# ── Services (orchestration: Store mutations + ops queries) ───────────────────


class OrgService:
    def __init__(self, store: Store):
        self.store = store

    def add_company(self, id_: CompanyId, name: str) -> Company:
        c = Company(id_, name)
        self.store.save(c)
        return c

    def add_employee(self, id_: EmployeeId, company_id: CompanyId, name: str, joined_on: date, minutes_per_day: int = 480) -> Employee:
        e = Employee(id_, company_id, name, joined_on, minutes_per_day)
        self.store.save(e)
        return e

    def add_holiday(self, company_id: CompanyId, dt: date, name: str) -> Holiday:
        h = Holiday(HolidayId(gen_id("hol")), company_id, dt, name)
        self.store.save(h)
        return h


class PolicyService:
    def __init__(self, store: Store):
        self.store = store

    def create(self, company_id: CompanyId, name: str, category: Category, body: PolicyBody, effective_start: date) -> PolicyVersion:
        pol = Policy(PolicyId(gen_id("pol")), company_id, name, category)
        ver = PolicyVersion(PolicyVersionId(gen_id("pv")), pol.id, 1, effective_start, None, body, now())
        self.store.save(pol)
        self.store.save(ver)
        return ver

    def publish(self, policy_id: PolicyId, body: PolicyBody, effective_start: date) -> PolicyVersion:
        snap = self.store.snapshot()
        # Close the current open version (effective_end=None) the day before the new one starts
        try:
            open_v = open_version(snap, policy_id)
            self.store.update(replace(open_v, effective_end=effective_start - timedelta(days=1)))
        except DomainError as e:
            if e.code != "not_found":
                raise
        ver = PolicyVersion(PolicyVersionId(gen_id("pv")), policy_id, next_version_number(snap, policy_id), effective_start, None, body, now())
        self.store.save(ver)
        return ver

    def assign(self, employee_id: EmployeeId, policy_id: PolicyId, effective_start: date, effective_end: date | None = None) -> Assignment:
        for a in self.store.all(Assignment):
            if a.employee_id == employee_id and a.policy_id == policy_id:
                if effective_end is None or a.effective_end is None or a.effective_start <= effective_end:
                    raise DomainError("assignment_overlap", employee_id=employee_id, policy_id=policy_id)
        a = Assignment(AssignmentId(gen_id("asgn")), employee_id, policy_id, effective_start, effective_end)
        self.store.save(a)
        return a


class RequestService:
    def __init__(self, store: Store):
        self.store = store

    def submit(self, employee_id: EmployeeId, category: Category, interval: Interval, reason: str = "") -> Request:
        snap = self.store.snapshot()
        emp = find_employee(snap, employee_id)
        _, ver = active_policy_for(snap, employee_id, category, anchor(interval))
        hols = holidays_for(snap, emp.company_id)
        charged = charge(interval, emp, ver.body.exclude_holidays, hols)
        rid, ts = RequestId(gen_id("req")), now()
        status = initial_status(ver.body.approval, ts)
        # Auto-approved requests skip Reserved entirely — consumptions are Committed immediately
        cstat = Committed(ts) if isinstance(status, Approved) else Reserved()
        ledger = build_ledger(snap, employee_id, category)
        cons = reserve_consumptions(ledger, ver.body, charged, rid, cstat, ts.date())
        req = Request(rid, employee_id, ver.id, category, interval, charged, status, reason, ts)
        self.store.save(req)
        self.store.save_all(cons)
        return req

    def decide(self, request_id: RequestId, decision: Decision) -> Request:
        snap = self.store.snapshot()
        req = find_request(snap, request_id)
        ts = now()
        new_status = transition(req.status, decision, ts)
        new_cstat = Committed(ts) if isinstance(decision, Approve) else Released(ts)
        self.store.transition_reserved(request_id, new_cstat)
        updated = replace(req, status=new_status)
        self.store.update(updated)
        return updated

    def approve(self, rid: RequestId, approver: str) -> Request:
        return self.decide(rid, Approve(approver))

    def deny(self, rid: RequestId, approver: str) -> Request:
        return self.decide(rid, Deny(approver))

    def cancel(self, rid: RequestId) -> Request:
        return self.decide(rid, Cancel())


class LedgerService:
    def __init__(self, store: Store):
        self.store = store

    def run_accrual(self, as_of: date) -> tuple[Grant, ...]:
        snap = self.store.snapshot()
        out: list[Grant] = []
        for emp, pol, ver in active_assignments(snap, as_of):
            existing = list(snap.grants) + out
            try:
                out.append(accrual_grant(ver, emp, pol.category, as_of, existing))
            except DomainError as e:
                if e.code not in ("accrual_not_applicable", "already_accrued"):
                    raise
        self.store.save_all(out)
        return tuple(out)

    def process_payroll(
        self, employee_id: EmployeeId, category: Category, worked: int, period_end: date, event_id: PayrollEventId
    ) -> Grant:
        snap = self.store.snapshot()
        if has_payroll_event(snap, event_id):
            raise DomainError("duplicate_event", event_id=event_id)
        _, ver = active_policy_for(snap, employee_id, category, period_end)
        g = payroll_grant(ver, employee_id, category, worked, event_id, period_end)
        self.store.save(g)
        return g

    def apply_carryover(self, employee_id: EmployeeId, category: Category, source_year: int) -> Grant | None:
        snap = self.store.snapshot()
        as_of = date(source_year, 12, 31)
        _, ver = active_policy_for(snap, employee_id, category, as_of)
        ledger = build_ledger(snap, employee_id, category)
        bal = compute_balance(ledger, as_of)
        # Pick the grant with the most remaining minutes as the carryover anchor (audit trail)
        prior = max(ledger.live_grants(as_of), key=ledger.remaining, default=None)
        if prior is None:
            return None
        try:
            g = carryover_grant(ver, employee_id, category, bal.available, source_year, prior.id)
            self.store.save(g)
            return g
        except DomainError as e:
            if e.code not in ("carryover_not_configured", "no_carryover_balance"):
                raise
            return None

    def balance(self, employee_id: EmployeeId, category: Category, as_of: date | None = None) -> Balance:
        snap = self.store.snapshot()
        at = as_of or date.today()
        return compute_balance(build_ledger(snap, employee_id, category), at)


class Domain:
    def __init__(self, store: Store):
        self.store = store
        self.org = OrgService(store)
        self.policies = PolicyService(store)
        self.requests = RequestService(store)
        self.ledger = LedgerService(store)
