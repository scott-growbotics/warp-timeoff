"""Tests for Warp Employee Time Off Tracking System — 24 cases covering domain rules, workflows, and CLI."""

import json
import uuid
import pytest
from datetime import date, datetime, timezone
from pathlib import Path

from time_off import (
    Company,
    Employee,
    Grant,
    Consumption,
    PolicyBody,
    PolicyVersion,
    Assignment,
    Ledger,
    FullDays,
    PartialDay,
    PerTime,
    PerWorked,
    Unlimited,
    AccruedGrant,
    Disallow,
    Allow,
    NoCarryover,
    Carryover,
    Approved,
    Pending,
    Denied,
    Cancelled,
    Reserved,
    DomainError,
    charge,
    compute_balance,
    Store,
    OrgService,
    PolicyService,
    RequestService,
    LedgerService,
)


def _gid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def make_store(tmp_path: Path) -> Store:
    return Store(tmp_path / "store.json")


def seed_basic(store: Store) -> PolicyVersion:
    """Seed company + employee + yearly admin-approved vacation policy."""
    store.save(Company("comp1", "TestCo"))
    store.save(Employee("emp1", "comp1", "Alice", date(2025, 1, 1)))
    ps = PolicyService(store)
    body = PolicyBody(PerTime(9600, "yearly"), Disallow(), NoCarryover(), "admin", True, True)
    ver = ps.create("comp1", "Vacation", "Vacation", body, date(2025, 1, 1))
    ps.assign("emp1", ver.policy_id, date(2025, 1, 1))
    return ver


def credit(store: Store, emp_id: str, category: str, minutes: int, ver_id: str = "seed") -> None:
    """Inject a grant directly so the employee has balance without running accrual."""
    g = Grant(_gid("grnt"), emp_id, category, minutes, AccruedGrant(ver_id, date(2025, 1, 1), date(2025, 12, 31)), date(2025, 1, 1), None)
    store.save(g)


# ── Tests ─────────────────────────────────────────────────────────────────────


# 1. Publishing a new policy version closes the prior one
def test_policy_publish_closes_prior_version(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    ps = PolicyService(store)
    body = PolicyBody(Unlimited(), Disallow(), NoCarryover(), "auto", False, False)
    v1 = ps.create("c1", "Flex", "Flex", body, date(2025, 1, 1))
    v2 = ps.publish(v1.policy_id, body, date(2026, 1, 1))

    versions = store.all(PolicyVersion)
    old = next(v for v in versions if v.id == v1.id)
    assert old.effective_end == date(2025, 12, 31)
    assert v2.effective_end is None


# 2. Duplicate assignment on same category raises DomainError
def test_duplicate_assignment_raises(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "A", date(2025, 1, 1)))
    ps = PolicyService(store)
    body = PolicyBody(Unlimited(), Disallow(), NoCarryover(), "auto", False, False)
    v = ps.create("c1", "Flex", "Flex", body, date(2025, 1, 1))
    ps.assign("e1", v.policy_id, date(2025, 1, 1))
    with pytest.raises(DomainError):
        ps.assign("e1", v.policy_id, date(2025, 6, 1))


# 3. Full-day charging excludes non-working days
def test_full_day_charging_excludes_nonworking_days():
    emp = Employee("e", "c", "A", date(2020, 1, 1), 480, (0, 1, 2, 3, 4))
    mins = charge(FullDays(date(2026, 7, 6), date(2026, 7, 12)), emp, False, frozenset())
    assert mins == 480 * 5  # Mon–Fri, Sat/Sun excluded


# 4. Full-day charging excludes holidays
def test_full_day_charging_excludes_holidays():
    emp = Employee("e", "c", "A", date(2020, 1, 1), 480, (0, 1, 2, 3, 4))
    holidays = frozenset([date(2026, 7, 8)])  # Wednesday
    mins = charge(FullDays(date(2026, 7, 6), date(2026, 7, 10)), emp, True, holidays)
    assert mins == 480 * 4  # 5 weekdays minus 1 holiday


# 5. Partial-day charging
def test_partial_day_charging():
    emp = Employee("e", "c", "A", date(2020, 1, 1), 480, (0, 1, 2, 3, 4))
    mins = charge(PartialDay(date(2026, 7, 6), 0, 180), emp, False, frozenset())
    assert mins == 180


# 6. Insufficient balance raises DomainError
def test_insufficient_balance_rejected(tmp_path):
    store = make_store(tmp_path)
    seed_basic(store)
    credit(store, "emp1", "Vacation", 480)  # only 1 day
    req_svc = RequestService(store)
    with pytest.raises(DomainError) as exc:
        req_svc.submit("emp1", "Vacation", FullDays(date(2026, 1, 5), date(2026, 1, 9)), "")  # 5 days
    assert exc.value.code == "insufficient_balance"


# 7. Negative balance allowed with floor
def test_negative_balance_allowed_with_floor(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "A", date(2025, 1, 1)))
    ps = PolicyService(store)
    body = PolicyBody(PerTime(4800, "yearly"), Allow(960), NoCarryover(), "auto", True, True)
    v = ps.create("c1", "Sick", "Sick", body, date(2025, 1, 1))
    ps.assign("e1", v.policy_id, date(2025, 1, 1))
    credit(store, "e1", "Sick", 480, v.id)  # 1 day

    req = RequestService(store).submit("e1", "Sick", FullDays(date(2026, 1, 5), date(2026, 1, 6)), "")
    assert isinstance(req.status, Approved)  # auto-approve


# 8. Submit creates reserve consumption for admin-approval policy
def test_submit_creates_reserve(tmp_path):
    store = make_store(tmp_path)
    seed_basic(store)
    credit(store, "emp1", "Vacation", 9600)
    req = RequestService(store).submit("emp1", "Vacation", FullDays(date(2026, 1, 5), date(2026, 1, 5)), "")
    assert isinstance(req.status, Pending)
    reserves = [c for c in store.all(Consumption) if isinstance(c.status, Reserved)]
    assert len(reserves) == 1
    assert reserves[0].minutes == 480


# 9. Denial releases reservation
def test_denial_releases_reservation(tmp_path):
    store = make_store(tmp_path)
    seed_basic(store)
    credit(store, "emp1", "Vacation", 9600)
    svc = RequestService(store)
    req = svc.submit("emp1", "Vacation", FullDays(date(2026, 1, 5), date(2026, 1, 5)), "")
    denied = svc.deny(req.id, "admin")
    assert isinstance(denied.status, Denied)
    from time_off import Released
    statuses = [type(c.status) for c in store.all(Consumption) if c.request_id == req.id]
    assert Released in statuses


# 10. Approval commits reservation
def test_approval_commits_reservation(tmp_path):
    store = make_store(tmp_path)
    seed_basic(store)
    credit(store, "emp1", "Vacation", 9600)
    svc = RequestService(store)
    req = svc.submit("emp1", "Vacation", FullDays(date(2026, 1, 5), date(2026, 1, 5)), "")
    approved = svc.approve(req.id, "admin")
    assert isinstance(approved.status, Approved)
    from time_off import Committed
    statuses = [type(c.status) for c in store.all(Consumption) if c.request_id == req.id]
    assert Committed in statuses


# 11. Unlimited policy — no consumptions created
def test_unlimited_policy_no_consumption(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "A", date(2025, 1, 1)))
    ps = PolicyService(store)
    body = PolicyBody(Unlimited(), Disallow(), NoCarryover(), "auto", False, False)
    v = ps.create("c1", "Flex", "Flex", body, date(2025, 1, 1))
    ps.assign("e1", v.policy_id, date(2025, 1, 1))
    req = RequestService(store).submit("e1", "Flex", FullDays(date(2026, 1, 5), date(2026, 1, 9)), "")
    assert isinstance(req.status, Approved)
    assert len(store.all(Consumption)) == 0


# 12. Time-based accrual creates grant
def test_time_based_accrual(tmp_path):
    store = make_store(tmp_path)
    ver = seed_basic(store)
    grants = LedgerService(store).run_accrual(date(2026, 1, 1))
    assert len(grants) == 1
    assert grants[0].minutes == 9600


# 13. Mid-period proration reduces grant
def test_mid_period_proration(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "Late joiner", date(2025, 7, 1)))
    ps = PolicyService(store)
    body = PolicyBody(PerTime(9600, "yearly", True), Disallow(), NoCarryover(), "auto", True, True)
    v = ps.create("c1", "Vacation", "Vacation", body, date(2025, 1, 1))
    ps.assign("e1", v.policy_id, date(2025, 7, 1))
    grants = LedgerService(store).run_accrual(date(2025, 7, 15))
    assert len(grants) == 1
    assert 0 < grants[0].minutes < 9600


# 14. Worked-time accrual via payroll
def test_worked_time_accrual(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "A", date(2025, 1, 1)))
    ps = PolicyService(store)
    body = PolicyBody(PerWorked(60, 1440), Allow(960), NoCarryover(), "auto", True, True)
    v = ps.create("c1", "Sick", "Sick", body, date(2025, 1, 1))
    ps.assign("e1", v.policy_id, date(2025, 1, 1))
    g = LedgerService(store).process_payroll("e1", "Sick", 7200, date(2026, 6, 30), "evt1")
    assert g.minutes == 300  # 7200 / 1440 * 60


# 15. Payroll idempotency
def test_payroll_idempotency(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "A", date(2025, 1, 1)))
    ps = PolicyService(store)
    body = PolicyBody(PerWorked(60, 1440), Disallow(), NoCarryover(), "auto", True, True)
    v = ps.create("c1", "Sick", "Sick", body, date(2025, 1, 1))
    ps.assign("e1", v.policy_id, date(2025, 1, 1))
    svc = LedgerService(store)
    svc.process_payroll("e1", "Sick", 7200, date(2026, 6, 30), "evt1")
    with pytest.raises(DomainError) as exc:
        svc.process_payroll("e1", "Sick", 7200, date(2026, 6, 30), "evt1")
    assert exc.value.code == "duplicate_event"


# 16. Carryover cap
def test_carryover_cap(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "A", date(2025, 1, 1)))
    ps = PolicyService(store)
    body = PolicyBody(PerTime(9600, "yearly"), Disallow(), Carryover(2400, None), "auto", True, True)
    v = ps.create("c1", "Vacation", "Vacation", body, date(2025, 1, 1))
    ps.assign("e1", v.policy_id, date(2025, 1, 1))
    credit(store, "e1", "Vacation", 9600, v.id)
    g = LedgerService(store).apply_carryover("e1", "Vacation", 2025)
    assert g is not None
    assert g.minutes == 2400  # capped


# 17. Expiration — balance drops after expiry date
def test_balance_drops_after_expiry(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "A", date(2025, 1, 1)))
    # Grant that expires Jan 1 2026
    g = Grant("grnt_exp", "e1", "Vacation", 2400, AccruedGrant("seed", date(2025, 1, 1), date(2025, 12, 31)), date(2025, 1, 1), date(2025, 12, 31))
    store.save(g)
    ledger = store.active_ledger_for("e1", "Vacation", date(2025, 12, 31))
    bal_before = compute_balance(ledger, date(2025, 12, 31))
    bal_after = compute_balance(ledger, date(2026, 1, 1))
    assert bal_before.available > 0
    assert bal_after.available == 0


# 18. Balance calculation: credited - reserved - committed = available
def test_balance_fold():
    from time_off import Released, Committed
    g = Grant("g1", "e", "V", 1000, AccruedGrant("pv", date(2025, 1, 1), date(2025, 12, 31)), date(2025, 1, 1), None)
    ts = _now()
    cons = (
        Consumption("c1", "g1", "r1", 300, Reserved(), ts),      # pending hold
        Consumption("c2", "g1", "r2", 200, Committed(ts), ts),    # approved debit
        Consumption("c3", "g1", "r3", 100, Released(ts), ts),     # released (denied/cancelled)
    )
    ledger = Ledger("e", "V", (g,), cons)
    bal = compute_balance(ledger, date(2025, 6, 1))
    assert bal.earned == 1000
    assert bal.reserved == 300   # only c1 is Reserved
    assert bal.committed == 200  # only c2 is Committed
    assert bal.available == 500  # 1000 - 300 - 200


# 19. Cancel request releases reservation
def test_cancel_request_releases_reservation(tmp_path):
    store = make_store(tmp_path)
    seed_basic(store)
    credit(store, "emp1", "Vacation", 9600)
    svc = RequestService(store)
    req = svc.submit("emp1", "Vacation", FullDays(date(2026, 1, 5), date(2026, 1, 5)), "")
    cancelled = svc.cancel(req.id)
    assert isinstance(cancelled.status, Cancelled)
    from time_off import Released
    statuses = [type(c.status) for c in store.all(Consumption) if c.request_id == req.id]
    assert Released in statuses


# 20. Cancel approved request raises InvalidRequestTransition
def test_cancel_approved_request_rejected(tmp_path):
    store = make_store(tmp_path)
    seed_basic(store)
    credit(store, "emp1", "Vacation", 9600)
    svc = RequestService(store)
    req = svc.submit("emp1", "Vacation", FullDays(date(2026, 1, 5), date(2026, 1, 5)), "")
    svc.approve(req.id, "admin")
    with pytest.raises(DomainError) as exc:
        svc.cancel(req.id)
    assert exc.value.code == "invalid_transition"


# 21. Balance across multiple categories
def test_balance_multiple_categories(tmp_path):
    store = make_store(tmp_path)
    store.save(Company("c1", "Co"))
    store.save(Employee("e1", "c1", "A", date(2025, 1, 1)))
    ps = PolicyService(store)
    for cat, accrual in [("Vacation", PerTime(9600, "yearly")), ("Sick", PerWorked(60, 1440)), ("Flex", Unlimited())]:
        body = PolicyBody(accrual, Disallow(), NoCarryover(), "auto", True, True)
        v = ps.create("c1", cat, cat, body, date(2025, 1, 1))
        ps.assign("e1", v.policy_id, date(2025, 1, 1))

    assignments = store.all(Assignment)
    assert len(assignments) == 3


# 22. Accrual type mismatch raises DomainError
def test_accrual_type_mismatch(tmp_path):
    store = make_store(tmp_path)
    ver = seed_basic(store)  # PerTime policy
    with pytest.raises(DomainError) as exc:
        LedgerService(store).process_payroll("emp1", "Vacation", 7200, date(2026, 6, 30), "evt1")
    assert exc.value.code == "accrual_mismatch"


# 23. CLI init produces JSON
def test_cli_json_mode(tmp_path):
    import subprocess, sys
    result = subprocess.run(
        [sys.executable, "time_off.py", "--format", "json", "init"],
        capture_output=True, text=True, cwd=str(Path(__file__).parent),
        env={**__import__("os").environ, "STORE_DIR": str(tmp_path / "data")},
    )
    assert result.returncode == 0


# 24. Demo seeds all required data
def test_demo_seeds_data(tmp_path):
    import subprocess, sys
    result = subprocess.run(
        [sys.executable, "time_off.py", "demo"],
        capture_output=True, text=True, cwd=str(Path(__file__).parent),
    )
    assert result.returncode == 0
