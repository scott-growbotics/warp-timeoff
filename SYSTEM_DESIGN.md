# Warp Employee Time Off Tracking System — Full Design Document

> **Context**: This document captures the complete design of the implemented system for the Warp product engineering take-home.
> It covers the prompt requirements, every design decision, all data models, key algorithms, edge case handling, and architectural tradeoffs.
> Written for LLM readability: explicit, unambiguous, self-contained.

---

## Table of Contents

1. [Problem Statement](#1-problem-statement)
2. [Formal Requirements (Domain Algebra)](#2-formal-requirements-domain-algebra)
3. [Architecture Overview](#3-architecture-overview)
4. [Data Model: All Types](#4-data-model-all-types)
5. [Core Algorithms](#5-core-algorithms)
6. [Ledger: The Audit Trail](#6-ledger-the-audit-trail)
7. [Request Lifecycle](#7-request-lifecycle)
8. [Accrual Mechanisms](#8-accrual-mechanisms)
9. [Edge Cases & Design Decisions](#9-edge-cases--design-decisions)
10. [Bonus Challenges](#10-bonus-challenges)
11. [Storage & Collections](#11-storage--collections)
12. [CLI Surface](#12-cli-surface)
13. [Testing Strategy](#13-testing-strategy)
14. [Known Tradeoffs & Out-of-Scope](#14-known-tradeoffs--out-of-scope)

---

## 1. Problem Statement

Companies need to offer configurable time-off policies (Vacation, Sick, Flex, etc.) to arbitrary groups of employees.
Employees need to track balances, request time off, and receive admin approval.
The system must be general enough to handle any permutation of company policy.

### Key source requirements

| Requirement | Source |
|---|---|
| Policies can be unlimited OR accrual-based | PDF p.2 |
| Accrual: per time (e.g. 20 days/year) OR per hours worked (e.g. 1 hr per 3 days) | PDF p.2 |
| Employees request time off by selecting days/times | PDF p.2–3 |
| Employees see their current balance before requesting | PDF p.2–3 |
| Admin approval flow | PDF p.4 |
| Policy updates must not corrupt historical data | PDF p.4 |
| Negative balance policy configurable | PDF p.4 |
| Mid-period joins must be handled (proration) | PDF p.4 |
| Standard work day: Mon–Fri 9–5 (8 hrs = 480 min) | PDF p.4 |
| Payroll service emits `on_payroll_processed` event with hours worked | PDF p.4 |
| Bonus: custom work hours (6-hr days) | PDF p.5 |
| Bonus: company holiday calendars | PDF p.5 |
| Bonus: carryover with caps and expiration | PDF p.5 |
| Bonus: tenure-based policy escalation | PDF p.5 |
| Evaluation: auditable — all changes tracked and logged | PDF p.5 |

---

## 2. Formal Requirements (Domain Algebra)

Each requirement is stated as a property over the domain types and functions.
The **Implementation** column names the exact construct that witnesses the property.
`𝕃(e,c)` denotes the set of ledger entries for employee `e` and category `c`.

---

### R1 — Balance Derivation Invariant

**Property**: Balance is never stored; it is always the fold of the ledger.

```
balance(e, c) ≝ fold_balance({ ℓ ∈ Ledger | ℓ.employee_id = e ∧ ℓ.category = c })

fold_balance : List[LedgerEntry] → Balance
  where Balance.available ≝
    Σ{ℓ.minutes | ℓ.delta = Credit}
  − Σ{ℓ.minutes | ℓ.delta = Reserve}
  + Σ{ℓ.minutes | ℓ.delta = Release}   -- Release subtracts from reserved
  − Σ{ℓ.minutes | ℓ.delta = Debit}
  − Σ{ℓ.minutes | ℓ.delta = Expire}
```

**Implementation**: `fold_balance()` in `operations.py` / `time_off.py`

---

### R2 — Accrual Coverage

**Property**: Every policy must be one of exactly three accrual modes; no mode is missing.

```
AccrualRule = UnlimitedAccrual
            | PerTimeAccrual(amount_minutes, period, timing, proration)
            | PerWorkedTimeAccrual(earn_minutes, per_worked_minutes, rounding)
```

**Implementation**: `AccrualRule` ADT in `models.py`. Pattern matches in `submit`, `run_scheduled`, `process_payroll` are exhaustive — unhandled cases are statically impossible.

---

### R3 — Policy Version Non-Overlap Invariant

**Property**: No two versions of the same policy may have overlapping effective periods.

```
∀ pv₁, pv₂ ∈ PolicyVersions :
  pv₁.policy_id = pv₂.policy_id ∧ pv₁ ≠ pv₂
  → ¬ ranges_overlap(pv₁.effective, pv₂.effective)

where ranges_overlap(a, b) ≝
  a.start ≤ b_end ∧ b.start ≤ a_end
  (b_end = ∞ when b is OpenRange)
```

**Implementation**: `validate_no_version_overlap()` enforced at `create_version` time. Raises `PolicyVersionOverlap`.

---

### R4 — Assignment Non-Overlap Invariant

**Property**: An employee may not be assigned two policies of the same category for overlapping periods.

```
∀ a₁, a₂ ∈ PolicyAssignments :
  a₁.employee_id = a₂.employee_id ∧ a₁ ≠ a₂
  ∧ category(a₁) = category(a₂)
  → ¬ ranges_overlap(a₁.effective, a₂.effective)

where category(a) ≝ PolicyVersions[a.policy_version_id].core.category
```

**Implementation**: `validate_no_assignment_overlap()` enforced at `assign` time. Raises `AssignmentOverlap`.

---

### R5 — Policy Resolution

**Property**: At any date there is at most one active policy per employee per category.

```
resolve_policy(e, c, d) : (EmployeeId, str, date) → Result[(PolicyAssignment, PolicyVersion), NoActivePolicy]

Succeeds iff ∃ a ∈ PolicyAssignments, v = PolicyVersions[a.policy_version_id] :
  a.employee_id = e
  ∧ d ∈ a.effective           -- date_in_range(d, a.effective)
  ∧ v.core.category = c
  ∧ d ∈ v.effective           -- date_in_range(d, v.effective)

R3 + R4 guarantee at most one such (a, v) exists.
```

**Implementation**: `resolve_policy()` in `operations.py`

---

### R6 — Charged Minutes

**Property**: Minutes charged for a request are a deterministic function of the interval, employee schedule, holiday rule, and company holidays — computed once at submit and frozen.

```
charged : (RequestInterval, EmployeeWorkConfig, HolidayRule, Set[date]) → Result[Minutes, InvalidInterval]

FullDaysInterval(s, e):
  charged = |{ d | s ≤ d ≤ e
                 ∧ d.weekday ∈ work_config.working_days
                 ∧ (holiday_rule = CountCompanyHolidays ∨ d ∉ company_holidays) }|
            × work_config.minutes_per_day

PartialDayInterval(d, sm, em):
  charged = em − sm   (if d is a working day and not an excluded holiday)
  charged = 0         (if d is an excluded holiday)
  Err(InvalidInterval) if em ≤ sm, or duration > minutes_per_day, or d not a working day
```

**Implementation**: `compute_charged_minutes()`. `TimeOffRequest.charged_minutes` is set at submit and never updated.

---

### R7 — Balance Check at Submit

**Property**: A request may only be submitted if the post-charge balance satisfies the policy's negative balance rule.

```
check_balance_rule(available, charged, rule) =
  let projected = available − charged in
  match rule with
  | DisallowNegative → Ok(()) if projected ≥ 0, else Err(InsufficientBalance(..., floor=0))
  | AllowNegative(floor) → Ok(()) if projected ≥ floor, else Err(InsufficientBalance(..., floor))

Skipped entirely when version.accrual = UnlimitedAccrual.
```

**Implementation**: `check_balance_rule()` called in `RequestService.submit` / `_check_balance`

---

### R8 — Request Lifecycle (State Machine)

**Property**: Request status transitions are a deterministic FSM; no transition out of a terminal state is possible.

```
States    = { Pending, Approved, Denied, Cancelled }
Terminal  = { Approved, Denied, Cancelled }
Initial   = Pending

Transitions:
  Pending  --approve→  Approved
  Pending  --deny   →  Denied
  Pending  --cancel →  Cancelled

∀ r ∈ Requests, action ∈ {approve, deny, cancel} :
  r.status ∈ Terminal → Err(InvalidRequestTransition(r.id, r.status, action))
```

**Implementation**: `resolve_pending_request()` guards all three transition operations.

---

### R9 — Ledger Atomicity per Transition

**Property**: Each request transition writes its full set of ledger entries in a single batch — no partial writes.

```
submit (accrual-based, RequiresAdminApproval):
  Δ = [ Reserve(charged) ]

submit (accrual-based, AutoApprove):
  Δ = [ Reserve(charged), Release(charged), Debit(charged) ]

approve (accrual-based):
  Δ = [ Release(charged), Debit(charged) ]

deny | cancel (accrual-based):
  Δ = [ Release(charged) ]

Any transition (UnlimitedAccrual):
  Δ = []  -- no ledger entries ever
```

**Implementation**: `_finalize_submit`, `_do_approve`, `_do_deny`, `_save_transition` write entries as a single `store.save("ledger", [...ledger, *new_entries])` call.

---

### R10 — Policy Update Non-Interference

**Property**: Changing accrual settings for a policy does not alter the governance of existing requests or their charged amounts.

```
∀ r ∈ Requests :
  r.policy_version_id is fixed at submit time
  ∧ charged_minutes(r) is fixed at submit time

A policy update creates pv_new with pv_new.effective.start > pv_old.effective.end (by R3).
Existing requests still reference pv_old.id.
```

**Implementation**: `TimeOffRequest.policy_version_id` is set once in `_finalize_submit` and never mutated. `dataclasses.replace()` on status change does not touch `policy_version_id`.

---

### R11 — Mid-Period Proration

**Property**: An employee who joins mid-period earns a prorated fraction of the period's accrual.

```
compute_time_accrual(accrual, joined, period_start, period_end) =
  match accrual.proration with
  | None              → accrual.amount_minutes
  | ActiveDaysFraction
  | PeriodFraction    →
      active_start = max(joined, period_start)
      if active_start > period_end then 0
      else accrual.amount_minutes × (period_end − active_start + 1) / (period_end − period_start + 1)
```

**Example**: Joined 2026-07-01, yearly policy 9600 min (20 days), period Jan 1–Dec 31 (365 days).
`active_days = 184`, earned = `9600 × 184 / 365 = 4831 min ≈ 10 days`.

**Implementation**: `compute_time_accrual()` in `operations.py`

---

### R12 — Worked-Time Accrual

**Property**: Payroll accrual is proportional to hours worked; idempotent on `event_id`.

```
compute_worked_time_accrual(accrual, worked) =
  raw = (worked / accrual.per_worked_minutes) × accrual.earn_minutes
  match accrual.rounding with
  | RoundDown            → ⌊raw⌋
  | RoundNearest         → round(raw)
  | CarryFractionForward → ⌊raw⌋  (fraction deferred to next period)

Idempotency: ∀ e₁, e₂ ∈ Ledger :
  e₁.idempotency = Idempotent(k) ∧ e₂.idempotency = Idempotent(k) → e₁ = e₂
```

**Implementation**: `compute_worked_time_accrual()` + `check_no_duplicate_payroll()` using `event_id` as key.

---

### R13 — Scheduled Accrual Idempotency

**Property**: Running scheduled accrual multiple times for the same period produces exactly one ledger entry.

```
∀ e ∈ EmployeeId, c ∈ Category, [ps, pe] ∈ AccrualPeriod :
  |{ ℓ ∈ 𝕃(e,c) | ℓ.reason = AccrualEarned
                 ∧ ℓ.payload = AccrualPayload(_, ps, pe)
                 ∧ ℓ.idempotency = Idempotent("accrual:e:c:ps:pe") }| ≤ 1
```

**Implementation**: `accrual_idempotency_key()` + `has_idempotent_entry()` check before writing.

---

### R14 — Tenure Escalation

**Property**: Accrual rate is the maximum qualifying band rate for the employee's current tenure.

```
resolve_accrual_with_tenure(base, bands, days_employed) =
  max_qualifying_band = argmax{ b.min_days_employed | b ∈ bands, b.min_days_employed ≤ days_employed }
  if max_qualifying_band exists then max_qualifying_band.accrual else base
```

**Implementation**: `resolve_accrual_with_tenure()` — sorts bands by `min_days_employed`, walks forward, last match wins.

---

### R15 — Holiday Non-Interference

**Property**: Company holidays do not count against employee balances when the policy excludes them.

```
∀ d ∈ CompanyHolidays(company_id), policy with holiday_rule = ExcludeCompanyHolidays :
  d is not counted in compute_charged_minutes(FullDaysInterval(...), ...)
  ∧ compute_charged_minutes(PartialDayInterval(d, ...), ...) = Ok(0)
```

**Implementation**: `compute_charged_minutes()` — holiday set passed as `frozenset[date]`, excluded per `holiday_rule`.

---

### R16 — Carryover Invariant

**Property**: At year-end, unused balance carries forward at most `cap` minutes, credited as a new ledger entry.

```
apply_carryover(e, c, year) =
  unused = balance(e, c).available_minutes
  match policy.carryover_rule with
  | NoCarryover → Err(CarryoverNotApplicable)
  | Carryover(Uncapped, exp)      → carry = unused
  | Carryover(Capped(max_m), exp) → carry = min(unused, max_m)
  if carry ≤ 0 → Err(CarryoverNotApplicable)
  else append LedgerEntry(Credit, carry, CarryoverApplied, payload(exp))
```

**Implementation**: `compute_carryover()` → `CarryoverService.apply_carryover()`

---

### R17 — Carryover Expiration Invariant

**Property**: Expiring carryover credits are exactly cancelled by an `Expire` entry once `as_of ≥ expires_on`, and this cancellation happens at most once per credit.

```
∀ ℓ ∈ 𝕃(e,c) where ℓ.reason = CarryoverApplied ∧ ℓ.payload = ExpiringCarryoverPayload(_, exp) :
  as_of ≥ exp →
    |{ x ∈ 𝕃(e,c) | x.payload = ExpirationPayload(source_entry_id = ℓ.id) }| = 1
```

**Implementation**: `compute_expiration()` checks `already_expired` before writing; `ExpirationPayload.source_entry_id` links back to the exact carryover credit.

---

### R18 — Auditability

**Property**: Every balance change is traceable to a cause with a structured payload; every approval decision is recorded.

```
∀ ℓ ∈ Ledger :
  ℓ.reason ∈ { AccrualEarned, RequestLifecycle, CarryoverApplied, ExpirationApplied, ManualCorrection }
  ∧ ℓ.payload ∈ LedgerPayload  -- structured, not a free string

∀ r ∈ Requests where r.status ∈ { Approved, Denied } :
  ∃ a ∈ Approvals : a.request_id = r.id ∧ a.decision matches r.status
```

**Implementation**: `LedgerEntry.payload : LedgerPayload` (tagged union); `Approval` written on every approve/deny including AutoApprove (`approver_id = "system"`).

---

### Summary Table

| Req | Property | Implementation |
|---|---|---|
| R1 | `balance = fold_balance(𝕃(e,c))` | `fold_balance()` |
| R2 | `AccrualRule` is a closed sum type | `AccrualRule` ADT |
| R3 | No version overlap per policy | `validate_no_version_overlap()` |
| R4 | No assignment overlap per employee+category | `validate_no_assignment_overlap()` |
| R5 | At most one active policy per (e, c, d) | `resolve_policy()` |
| R6 | Charged minutes frozen at submit | `compute_charged_minutes()`, `TimeOffRequest.charged_minutes` |
| R7 | Balance check at submit | `check_balance_rule()` |
| R8 | Request is a well-typed FSM | `resolve_pending_request()` |
| R9 | Ledger writes are atomic per transition | Single `store.save` per transition |
| R10 | Policy update doesn't alter existing requests | `policy_version_id` snapshot |
| R11 | Mid-period join prorates accrual | `compute_time_accrual()` with `ActiveDaysFraction` |
| R12 | Worked-time accrual is proportional + idempotent | `compute_worked_time_accrual()` + `event_id` |
| R13 | Scheduled accrual is idempotent per period | `accrual_idempotency_key()` |
| R14 | Tenure escalates accrual rate | `resolve_accrual_with_tenure()` |
| R15 | Holidays excluded from charged minutes | `compute_charged_minutes()` with `frozenset[date]` |
| R16 | Carryover ≤ cap credited at year-end | `compute_carryover()` |
| R17 | Expiring carryover cancelled exactly once | `compute_expiration()` + `source_entry_id` |
| R18 | Every balance change has a structured cause | `LedgerPayload` ADT + `Approval` records |

---

## 3. Architecture Overview

```
Domain ADTs (frozen dataclasses, NewTypes, no kind tags)
    ↓
Pure Functions (no I/O, pattern-matched on ADTs)
    ↓
Services (command-driven, Result[T, DomainError] returning)
    ↓
Store (append/rewrite JSON files; serialize at boundary only)
    ↓
CLI (Typer — construct Cmd, call service, emit human or JSON)
```

### Key design properties

- **Append-only ledger**: `Balance` is never stored; always derived by folding `LedgerEntry` records. The ledger *is* the audit trail.
- **Result ADT**: Domain errors are values (`Ok(v) | Err(e)`), not exceptions. Errors propagate via `bind`/`map`.
- **No `kind` fields in domain**: Python `match/case` dispatches on class. `"type"` discriminator only appears in serialized JSON.
- **Frozen dataclasses**: All domain types are immutable. Mutations use `dataclasses.replace()`.
- **NewTypes**: `EmployeeId`, `RequestId`, `Minutes`, etc. are semantic wrappers that prevent ID mixups at zero runtime cost.
- **Versioned policies**: Updating accrual settings creates a new `PolicyVersion` with a new effective date range, never mutating existing versions. Historical requests retain their original `policy_version_id`.
- **Command pattern**: Every service operation takes a typed `Cmd` dataclass, decoupling validation from execution.

### File structure

| File | Role |
|---|---|
| `time_off.py` | Single-file MVP: all types, logic, services, CLI in one file |
| `models.py` | Refactored: domain ADTs, NewTypes, command types, error types |
| `operations.py` | Refactored: pure stateless domain functions |
| `infra.py` | Refactored: `Store`, `PolicyService`, `RequestService`, `AccrualService`, `BalanceService`, `HolidayService`, `EmployeeService`, `CarryoverService` |
| `test_time_off.py` | 25 pytest tests |
| `data/*.json` | Persisted collections |

---

## 4. Data Model: All Types

### 4.1 Primitive IDs (NewTypes)

All IDs are branded string primitives. They are structurally identical to `str` at runtime but distinct types at the type-checker level.

```
EmployeeId, CompanyId, PolicyId, PolicyVersionId
AssignmentId, RequestId, ApprovalId, LedgerEntryId, ApproverId, EventId
Minutes  # int, in minutes — all time quantities use minutes as the unit
```

### 4.2 Company

```python
Company:
  id: CompanyId
  name: str
```

### 4.3 Employee

```python
EmployeeWorkConfig:
  minutes_per_day: Minutes = 480   # default 8 hours
  working_days: tuple[int, ...] = (0, 1, 2, 3, 4)  # Mon=0 ... Fri=4

Employee:
  id: EmployeeId
  company_id: CompanyId
  name: str
  joined_on: date                  # used for proration and tenure calculation
  work_config: EmployeeWorkConfig  # per-employee custom work hours
```

### 4.4 DateRange ADT

Policies and assignments have effective date ranges. A range is either bounded (closed) or open-ended (unbounded future).

```
DateRange = ClosedRange | OpenRange

ClosedRange: start: date, end: date
OpenRange:   start: date             # no end — "from date forward"
```

Helper functions:
- `date_in_range(d, r)` — returns bool
- `ranges_overlap(a, b)` — used for overlap validation

### 4.5 AccrualRule ADT

Three mutually exclusive accrual modes:

```
AccrualRule = UnlimitedAccrual | PerTimeAccrual | PerWorkedTimeAccrual

UnlimitedAccrual:
  # No balance tracking. Requests always succeed (no ledger debit).

PerTimeAccrual:
  amount_minutes: Minutes       # e.g. 9600 = 20 days * 480 min/day
  period: AccrualPeriod         # Weekly | BiWeekly | SemiMonthly | Monthly | Quarterly | Yearly
  timing: AccrualTiming         # StartOfPeriod | EndOfPeriod
  proration: ProrationRule      # None | ActiveDaysFraction | PeriodFraction

PerWorkedTimeAccrual:
  earn_minutes: Minutes         # how many minutes earned...
  per_worked_minutes: Minutes   # ...per this many minutes worked
  rounding: AccrualRounding     # RoundDown | RoundNearest | CarryFractionForward
```

### 4.6 NegativeBalanceRule ADT

```
NegativeBalanceRule = DisallowNegative | AllowNegative

DisallowNegative:  # reject any request that would go below 0
AllowNegative:
  floor_minutes: Minutes  # allow going negative down to this floor (e.g. -960 = -2 days)
```

### 4.7 CarryoverRule ADT

```
CarryoverRule = NoCarryover | Carryover

NoCarryover:  # unused balance is forfeited at year end

Carryover:
  cap: CarryoverCap        # Uncapped | Capped(max_minutes)
  expiration: ExpirationPolicy

ExpirationPolicy = NoExpiration | ExpireAfterNewYear | ExpireOnFixedDate

NoExpiration:          # carried balance never expires
ExpireAfterNewYear:
  days: int            # expires N days after Jan 1 of the new year (e.g. 90 = April 1)
ExpireOnFixedDate:
  month: int
  day: int             # expires on this date in the new year
```

### 4.8 PolicyCore

Settings that apply to all accrual types:

```python
PolicyCore:
  category: str                            # "Vacation", "Sick", "Flex", etc. — free-form string
  paid: bool                               # is this paid leave?
  approval_mode: ApprovalMode              # "AutoApprove" | "RequiresAdminApproval"
  negative_balance_rule: NegativeBalanceRule
  carryover_rule: CarryoverRule
  holiday_rule: HolidayRule                # "ExcludeCompanyHolidays" | "CountCompanyHolidays"
```

### 4.9 PolicyVersion

A versioned snapshot of a policy at a point in time. Never mutated after creation.

```python
PolicyVersion:
  id: PolicyVersionId
  policy_id: PolicyId             # groups versions of the same policy together
  company_id: CompanyId
  name: str
  description: str
  effective: DateRange            # when this version is active
  core: PolicyCore
  accrual: AccrualRule
  tenure_bands: tuple[TenureBand, ...]  # ordered by min_days_employed; overrides base accrual
  created_at: datetime
```

**Versioning invariant**: Two `PolicyVersion` records with the same `policy_id` must not have overlapping `effective` ranges. Enforced by `validate_no_version_overlap()`.

### 4.10 TenureBand

Allows accrual rate to escalate based on how long an employee has been at the company.

```python
TenureBand:
  min_days_employed: int  # e.g. 365 = after 1 year
  accrual: AccrualRule    # the accrual rule that kicks in at this tenure threshold
```

Resolution: `resolve_accrual_with_tenure()` finds the highest `TenureBand` whose `min_days_employed <= days_employed` and returns its `accrual`. Falls back to the policy's base `accrual` if no band matches.

### 4.11 PolicyAssignment

Links an employee to a specific `PolicyVersion` for a date range.

```python
PolicyAssignment:
  id: AssignmentId
  employee_id: EmployeeId
  policy_version_id: PolicyVersionId
  effective: DateRange
```

**Overlap invariant**: An employee may not have two assignments for the same `category` with overlapping `effective` ranges. Enforced by `validate_no_assignment_overlap()`.

### 4.12 RequestInterval ADT

```
RequestInterval = FullDaysInterval | PartialDayInterval

FullDaysInterval:
  start_date: date
  end_date: date    # inclusive

PartialDayInterval:
  date: date
  start_minute: Minutes  # e.g. 0 = 9am
  end_minute: Minutes    # e.g. 240 = 1pm (4 hours)
```

### 4.13 TimeOffRequest

```python
TimeOffRequest:
  id: RequestId
  employee_id: EmployeeId
  category: str
  reason: str
  interval: RequestInterval
  charged_minutes: Minutes         # pre-computed at submit time
  status: RequestStatus            # "Pending" | "Approved" | "Denied" | "Cancelled"
  submitted_at: datetime
  policy_version_id: PolicyVersionId  # snapshot of which policy version governed this request
```

`charged_minutes` is computed at submit time and frozen. This means policy changes or holiday calendar changes after submission do not retroactively alter a pending request's cost.

### 4.14 Approval

An immutable record of each approve/deny decision.

```python
Approval:
  id: ApprovalId
  request_id: RequestId
  approver_id: ApproverId   # "system" for AutoApprove
  decision: "Approve" | "Deny"
  decided_at: datetime
```

### 4.15 CompanyHoliday

```python
CompanyHoliday:
  company_id: CompanyId
  date: date
  name: str  # e.g. "Independence Day"
```

### 4.16 LedgerEntry

The fundamental unit of the audit trail. Every balance change — credit, reservation, release, debit, expiration — is a ledger entry.

```python
LedgerEntry:
  id: LedgerEntryId
  employee_id: EmployeeId
  category: str
  delta: LedgerDelta          # "Credit" | "Reserve" | "Release" | "Debit" | "Expire"
  minutes: Minutes            # always positive; delta determines sign
  reason: LedgerReason        # "AccrualEarned" | "RequestLifecycle" | "CarryoverApplied" | "ExpirationApplied" | "ManualCorrection"
  payload: LedgerPayload      # structured context for what caused this entry
  at: datetime
  idempotency: IdempotencyKey # Idempotent(key) | FireAndForget()
```

#### LedgerPayload ADT (structured audit context)

```
LedgerPayload = AccrualPayload | PayrollPayload | RequestPayload
              | PermanentCarryoverPayload | ExpiringCarryoverPayload
              | ExpirationPayload | ManualCorrectionPayload

AccrualPayload:            policy_version_id, period_start, period_end
PayrollPayload:            policy_version_id, period_start, period_end, worked_minutes
RequestPayload:            request_id
PermanentCarryoverPayload: source_year
ExpiringCarryoverPayload:  source_year, expires_on: date
ExpirationPayload:         source_entry_id: LedgerEntryId, expires_on: date
ManualCorrectionPayload:   note: str
```

#### IdempotencyKey ADT

```
IdempotencyKey = Idempotent(key: str) | FireAndForget()

Idempotent:    keyed entry — duplicates are detected and rejected
FireAndForget: no idempotency needed (e.g. request lifecycle events)
```

### 4.17 Balance (derived, never stored)

```python
Balance:
  credited_minutes: Minutes
  reserved_minutes: Minutes
  debited_minutes: Minutes
  expired_minutes: Minutes
  available_minutes: Minutes  # = credited - reserved - debited - expired
```

Balance is computed by `fold_balance(entries)` — a pure function over a list of `LedgerEntry` records.

### 4.18 Domain Error Types (exhaustive)

All domain errors are value types, not exceptions (except for pydantic's exception-based inheritance in the refactored version):

```
DomainError =
  PolicyVersionOverlap      # two versions of same policy have overlapping effective dates
  | AssignmentOverlap       # employee has overlapping assignments for same category
  | NoActivePolicy          # no policy assignment active for employee/category/date
  | InvalidInterval         # bad date range (end before start, no working days, etc.)
  | InsufficientBalance     # requested > available (given NegativeBalanceRule)
  | InvalidRequestTransition # tried to approve/deny/cancel a non-Pending request
  | RequestNotFound
  | EmployeeNotFound
  | CompanyNotFound
  | PolicyNotFound
  | PolicyVersionNotFound
  | DuplicatePayrollEvent   # same event_id processed twice (idempotency guard)
  | AccrualTypeMismatch     # payroll event on a PerTime policy, etc.
  | ValidationError         # field-level validation
  | AccrualNotApplicable    # scheduled accrual skipped (not due yet, or unlimited policy)
  | CarryoverNotApplicable  # carryover skipped (NoCarryover policy, or balance <= 0)
```

---

## 5. Core Algorithms

### 5.1 Balance Folding

```python
def fold_balance(entries: list[LedgerEntry]) -> Balance:
    credited = reserved = debited = expired = 0
    for e in entries:
        match e.delta:
            case "Credit":  credited += e.minutes
            case "Reserve": reserved += e.minutes
            case "Release": reserved -= e.minutes
            case "Debit":   debited  += e.minutes
            case "Expire":  expired  += e.minutes
    available = credited - reserved - debited - expired
    return Balance(credited, reserved, debited, expired, available)
```

`Release` *subtracts* from `reserved` (it releases a hold). `available` accounts for all four buckets.

### 5.2 Charged Minutes Computation

**Full days**:
```
charged = count of days in [start_date, end_date] where:
  - weekday is in employee.work_config.working_days
  - AND (holiday_rule != "ExcludeCompanyHolidays" OR day not in company_holidays)
charged_minutes = day_count * employee.work_config.minutes_per_day
```

**Partial day**:
```
charged_minutes = end_minute - start_minute
validated: end > start, duration <= minutes_per_day, day is a working day
if holiday excluded: returns 0 (not an error)
```

### 5.3 Policy Resolution

To find the active policy for `(employee_id, category, as_of_date)`:
1. Scan `PolicyAssignment` records for this employee
2. Check `date_in_range(as_of, assignment.effective)`
3. Look up the `PolicyVersion` for the assignment
4. Check `version.core.category == category`
5. Check `date_in_range(as_of, version.effective)`
6. Return first match, or `Failure(NoActivePolicy(...))`

### 5.4 Tenure Resolution

```python
def resolve_accrual_with_tenure(base_accrual, tenure_bands, days_employed):
    best = base_accrual
    for band in sorted(tenure_bands, key=lambda b: b.min_days_employed):
        if days_employed >= band.min_days_employed:
            best = band.accrual
    return best
```

The highest qualifying band wins. This means bands must be defined in ascending order of tenure but are sorted defensively.

### 5.5 Time-Based Accrual (PerTimeAccrual)

```python
def compute_time_accrual(accrual, employee_joined, period_start, period_end):
    match accrual.proration:
        case "None":
            return accrual.amount_minutes  # full amount regardless of join date
        case "ActiveDaysFraction" | "PeriodFraction":
            active_start = max(employee_joined, period_start)
            if active_start > period_end:
                return 0  # not employed during this period
            active_days = (period_end - active_start).days + 1
            total_days = (period_end - period_start).days + 1
            return accrual.amount_minutes * active_days // total_days
```

**Mid-period join example**: Employee joins July 1 on a yearly policy of 20 days (9600 min). Period is Jan 1 – Dec 31 (365 days). Active days = 184. Earned = 9600 * 184 / 365 = 4831 min ≈ 10 days.

### 5.6 Worked-Time Accrual (PerWorkedTimeAccrual)

```python
def compute_worked_time_accrual(accrual, worked_minutes):
    raw = (worked_minutes / accrual.per_worked_minutes) * accrual.earn_minutes
    match accrual.rounding:
        case "RoundDown":            return int(raw)
        case "RoundNearest":         return round(raw)
        case "CarryFractionForward": return int(raw)  # fraction carried to next period (simplified)
```

**Example**: Earn 60 min per 1440 min worked (1 hr/day). Worked 7200 min (15 days). Earned = (7200/1440) * 60 = 300 min = 5 hours.

### 5.7 Scheduled Accrual Idempotency

Each scheduled accrual entry is keyed by:
```
"accrual:{employee_id}:{category}:{period_start}:{period_end}"
```

Before writing a new `Credit` entry, the ledger is scanned for an existing entry with the same idempotency key. This allows `run_scheduled` to be called multiple times safely (e.g. re-run after failure, cron overlap).

### 5.8 Payroll Event Idempotency

Payroll accrual uses the `event_id` from the `on_payroll_processed` event as an idempotency key. Duplicate event IDs are rejected with `DuplicatePayrollEvent`.

### 5.9 Carryover Computation

```python
def compute_carryover(balance, rule, employee_id, category, source_year, at):
    match rule:
        case NoCarryover(): return Failure(CarryoverNotApplicable(...))
        case Carryover(cap, expiration):
            unused = balance.available_minutes
            if unused <= 0: return Failure(CarryoverNotApplicable(...))
            if cap == Capped(max_m): unused = min(unused, max_m)
            # determine expiration date
            match expiration:
                case NoExpiration():        payload = PermanentCarryoverPayload(source_year)
                case ExpireAfterNewYear(d): payload = ExpiringCarryoverPayload(source_year, date(year+1,1,1)+timedelta(d))
                case ExpireOnFixedDate(m,d):payload = ExpiringCarryoverPayload(source_year, date(year+1,m,d))
            return Success(LedgerEntry(..., "Credit", unused, "CarryoverApplied", payload))
```

### 5.10 Expiration Check

```python
def compute_expiration(entries, employee_id, category, as_of):
    result = []
    for e in entries:
        if e.reason != "CarryoverApplied" or e.delta != "Credit": continue
        match e.payload:
            case ExpiringCarryoverPayload(expires_on=exp) if as_of >= exp:
                already_expired = any(
                    isinstance(x.payload, ExpirationPayload) and x.payload.source_entry_id == e.id
                    for x in entries
                )
                if not already_expired:
                    result.append(LedgerEntry(..., "Expire", e.minutes, "ExpirationApplied",
                                             ExpirationPayload(e.id, exp)))
    return result
```

The `source_entry_id` in `ExpirationPayload` links the expiration event back to the specific carryover credit it cancels, for full auditability.

---

## 6. Ledger: The Audit Trail

The ledger is append-only. Every balance change is a record. Balance is always computed by folding the ledger.

### 6.1 Delta Semantics

| Delta | Effect on Balance | When Written |
|---|---|---|
| `Credit` | Increases `credited_minutes` | Scheduled accrual, payroll accrual, carryover |
| `Reserve` | Increases `reserved_minutes` (holds balance) | Request submitted (accrual-based) |
| `Release` | Decreases `reserved_minutes` (frees hold) | Request approved/denied/cancelled (releases reserve) |
| `Debit` | Increases `debited_minutes` (permanent deduction) | Request approved |
| `Expire` | Increases `expired_minutes` | Carryover balance expires |

**Available** = credited − reserved − debited − expired

### 6.2 Request Lifecycle → Ledger Sequence

#### RequiresAdminApproval policy (accrual-based)

```
submit:   Reserve(charged)
approve:  Release(charged), Debit(charged)
deny:     Release(charged)
cancel:   Release(charged)
```

#### AutoApprove policy (accrual-based)

```
submit:   Reserve(charged), Release(charged), Debit(charged)
          (all written atomically in one submit call)
```

#### Unlimited policy (any approval mode)

```
submit:   (no ledger entries — no balance to track)
approve:  (no ledger entries)
```

### 6.3 Reason Codes

| Reason | When Used |
|---|---|
| `AccrualEarned` | Scheduled time-based accrual, payroll worked-time accrual |
| `RequestLifecycle` | Reserve/Release/Debit entries tied to request submit/approve/deny/cancel |
| `CarryoverApplied` | Year-end carryover credit |
| `ExpirationApplied` | Expiration of a carryover credit |
| `ManualCorrection` | Admin adjustment (supported by `ManualCorrectionPayload`) |

---

## 7. Request Lifecycle

### 7.1 State Machine

```
                 submit
                   │
                   ▼
              [ Pending ]
             /     |      \
        approve   deny   cancel
           │       │       │
           ▼       ▼       ▼
      [Approved] [Denied] [Cancelled]
```

Transitions out of terminal states (`Approved`, `Denied`, `Cancelled`) are rejected with `InvalidRequestTransition`.

### 7.2 Submit Validation Steps (in order)

1. Employee exists (`EmployeeNotFound` if not)
2. Active policy exists for employee/category/date (`NoActivePolicy` if not)
3. `charged_minutes` computed (holidays excluded if applicable)
4. Balance check (skipped for `UnlimitedAccrual`): `check_balance_rule(available, charged, rule)`
5. Ledger entries written (Reserve, and if AutoApprove: Release + Debit)
6. `TimeOffRequest` record written with computed `charged_minutes` and snapshot `policy_version_id`

### 7.3 Approve/Deny/Cancel Validation

1. Request must exist (`RequestNotFound` if not)
2. Request must be `Pending` (`InvalidRequestTransition` if not)
3. Accrual rule looked up from the request's `policy_version_id`
4. Ledger entries written (Release, and if Approve: Debit)
5. `Approval` record written with `approver_id` and `decided_at`

---

## 8. Accrual Mechanisms

### 8.1 Time-Based Accrual: Scheduled Trigger

Triggered by calling `accrual run-scheduled --as-of-date DATE`.
In production this would be a cron job.

Flow:
1. Load all `PolicyAssignment` records (optionally filtered by employee or category)
2. For each assignment, look up its `PolicyVersion`
3. Skip if version is not `PerTimeAccrual`
4. Compute `period_start, period_end` for `as_of_date` based on `accrual.period`
5. Check idempotency key — skip if already credited for this period
6. Resolve accrual rule with tenure
7. Compute proration if employee joined mid-period
8. Write `Credit` ledger entry if amount > 0

### 8.2 Worked-Time Accrual: Payroll Event Trigger

Triggered by calling `payroll process` (models `on_payroll_processed` event handler).
In production this would be an event subscription.

Flow:
1. Idempotency check on `event_id`
2. Resolve active policy for employee/category at `period_end`
3. Must be `PerWorkedTimeAccrual` (errors on `UnlimitedAccrual` or `PerTimeAccrual`)
4. Compute earned minutes from `worked_minutes`
5. Write `Credit` ledger entry with `PayrollPayload` (includes `worked_minutes` for full auditability)

### 8.3 Accrual Period Bounds

Period boundaries are computed from `as_of_date`:

| Period | Bounds |
|---|---|
| `Yearly` | Jan 1 – Dec 31 of `as_of_date.year` |
| `Monthly` | First–last day of `as_of_date.month` |
| `Quarterly` | First day of quarter – last day of quarter |
| `Weekly` | Monday – Sunday of `as_of_date`'s week |
| `BiWeekly` | Monday – Sunday+7 of `as_of_date`'s week |
| `SemiMonthly` | 1–15 or 16–EOM |

---

## 9. Edge Cases & Design Decisions

### 9.1 Policy Updates Mid-Flight

**Problem**: Company wants to change accrual rate (e.g. from 20 to 25 days/year).

**Solution**: Create a new `PolicyVersion` with a future `effective.start`. The old version remains untouched. The `validate_no_version_overlap()` guard ensures no two versions of the same policy have overlapping effective dates.

Employees get assigned to the new version (also with a future effective date) via `policy assign`. Pending requests retain their original `policy_version_id`, so approval/denial uses the same policy that governed the original submission — no retroactive surprises.

### 9.2 Negative Balances

**Decision**: Configurable per policy via `NegativeBalanceRule`.

- `DisallowNegative()`: Request rejected if `available - charged < 0`
- `AllowNegative(floor_minutes=-960)`: Request allowed down to the floor (e.g. -2 days)

This allows sick leave policies to let employees "borrow" against future accruals while vacation policies remain strict.

### 9.3 Mid-Period Joins

**Problem**: Employee joins July 1. Policy is 20 days/year. Do they get 20 days or 10?

**Solution**: `ActiveDaysFraction` proration. `compute_time_accrual()` computes `max(joined_on, period_start)` as the active start, then prorates: `amount * active_days / total_days`.

For a yearly policy with a monthly accrual schedule, proration applies per month. For a yearly policy with a yearly accrual schedule, it applies once at the start of the year (or at first eligibility).

### 9.4 Holiday Interaction with Requests

When `holiday_rule == "ExcludeCompanyHolidays"`:
- The charging calculation skips holidays when counting billable days
- A request for July 1–7 with July 4 as a holiday charges 4 working days, not 5
- A partial-day request on a holiday returns `charged_minutes = 0` (not an error)

When `holiday_rule == "CountCompanyHolidays"`:
- Holidays count like any other working day

### 9.5 Carryover & Expiration Flow

Year-end process (must be triggered manually or by cron in this MVP):

1. Call `CarryoverService.apply_carryover(employee_id, category, source_year)`
2. This reads the year-end balance, applies the cap, and writes a `Credit` entry with `CarryoverApplied` reason
3. If `expiration != NoExpiration`, the payload is `ExpiringCarryoverPayload(source_year, expires_on)`
4. At or after `expires_on`, calling `CarryoverService.apply_expiration()` scans for unmatched `ExpiringCarryoverPayload` credits and writes `Expire` entries

The expiration is idempotent: it checks for an existing `ExpirationPayload` entry pointing to the same carryover credit before writing a new one.

### 9.6 Tenure-Based Policy Changes

`TenureBand` entries on a `PolicyVersion` allow the accrual rate to escalate without creating a new policy version. Example:

```python
PolicyVersion(
    accrual=PerTimeAccrual(9600, "Yearly", ...),  # base: 20 days
    tenure_bands=(
        TenureBand(min_days_employed=365,  accrual=PerTimeAccrual(12000, "Yearly", ...)),  # 1yr: 25 days
        TenureBand(min_days_employed=1825, accrual=PerTimeAccrual(14400, "Yearly", ...)),  # 5yr: 30 days
    )
)
```

`resolve_accrual_with_tenure()` finds the highest qualifying band at scheduled accrual time.

### 9.7 charged_minutes Frozen at Submit Time

The `charged_minutes` on a `TimeOffRequest` is computed at submit and never recalculated. This means:
- If holidays are added after submission, the charge doesn't change
- If the employee's work config changes, the charge doesn't retroactively change
- The ledger entry references the correct amount regardless of later policy changes

This is intentional — it makes the system auditable and predictable. The `policy_version_id` snapshot on the request provides the context for any future dispute.

### 9.8 AutoApprove vs RequiresAdminApproval

Both are handled in the same `submit` code path via pattern matching on `approval_mode`. AutoApprove policies write Reserve + Release + Debit atomically in a single submit call and create a system-issued `Approval` record (`approver_id = "system"`).

---

## 10. Bonus Challenges

### 10.1 Custom Work Hours

`EmployeeWorkConfig(minutes_per_day, working_days)` is stored per employee.
- `minutes_per_day=360` for 6-hour days
- `working_days=(0,1,2,3,4)` for Mon–Fri, or `(0,1,2,3)` for 4-day weeks

Both `compute_charged_minutes()` and `compute_time_accrual()` use `work_config.minutes_per_day` so the math is consistent for any schedule.

### 10.2 Company Holiday Calendars

`CompanyHoliday(company_id, date, name)` is stored per company/date.

At request submit time, the employee's company holidays are loaded as a `frozenset[date]`. The `holiday_rule` on the policy determines whether they're excluded.

Multiple companies with different holiday calendars are fully supported since holidays are scoped to `company_id`.

### 10.3 Carryover with Caps

`Carryover(cap=Capped(max_minutes=2400), expiration=ExpireAfterNewYear(90))` means:
- At most 2400 min (5 days) carries over
- Carried balance expires 90 days after Jan 1 (≈ April 1)

`Uncapped()` allows unlimited carryover.

### 10.4 Tenure-Based Policies

See §9.6 above. `TenureBand` records are embedded in `PolicyVersion` — no separate policy version needed for each tenure tier.

---

## 11. Storage & Collections

JSON files, one per collection. The `Store` class manages (de)serialization via `cattrs` (refactored) or a custom `converter` (single-file).

| Collection | File | Type |
|---|---|---|
| `companies` | `companies.json` | `Company` |
| `employees` | `employees.json` | `Employee` |
| `policy_versions` | `policy_versions.json` | `PolicyVersion` |
| `policy_assignments` | `policy_assignments.json` | `PolicyAssignment` |
| `holidays` | `holidays.json` | `CompanyHoliday` |
| `requests` | `requests.json` | `TimeOffRequest` |
| `approvals` | `approvals.json` | `Approval` |
| `ledger` | `ledger_entries.json` | `LedgerEntry` |

Mutations are full-file rewrites (acceptable for MVP; production would use a database with transactions).

### Serialization

ADTs are serialized with a `"type"` discriminator field matching the class name (e.g. `{"type": "PerTimeAccrual", "amount_minutes": 9600, ...}`). Tagged union strategies via `cattrs.configure_tagged_union`.

All primitive IDs (`EmployeeId`, `Minutes`, etc.) are round-tripped correctly via NewType structure hooks.

---

## 12. CLI Surface

21 commands organized into 8 sub-apps. All support `--mode human` (default, rich tables) and `--mode json` (structured envelope).

### JSON Output Envelope

```json
{
  "ok": true,
  "command": "balance.show",
  "data": { "credited_minutes": 9600, "available_minutes": 7200, ... },
  "errors": [],
  "meta": { "version": "0.1.0" }
}
```

Error responses use exit code 2:
```json
{
  "ok": false,
  "command": "request.submit",
  "data": null,
  "errors": [{ "code": "InsufficientBalance", "message": "...", "details": {...} }],
  "meta": { "version": "0.1.0" }
}
```

### Full Command Table

| Command | Description |
|---|---|
| `init [--reset]` | Initialize data directory |
| `demo` | Seed realistic data (company, employees, 3 policies, accruals, requests) |
| `employee list` | List all employees |
| `employee show --employee-id ID` | Show employee with work config |
| `policy list` | List all policy versions |
| `policy create-version` | Create new policy version with all parameters |
| `policy assign` | Assign a policy version to an employee for a date range |
| `holiday add` | Add company holiday |
| `holiday list` | List holidays, optionally filtered by company |
| `accrual run-scheduled --as-of-date DATE` | Run time-based accrual (cron trigger) |
| `payroll process` | Process payroll event for worked-time accrual |
| `request submit` | Submit time-off request (full-day or partial-day) |
| `request approve` | Approve pending request |
| `request deny` | Deny pending request |
| `request cancel` | Cancel pending request |
| `request list` | List requests with optional employee/status filters |
| `request show` | Show single request detail |
| `balance summary` | All category balances for an employee |
| `balance show` | Balance for one employee/category |
| `balance explain` | Balance with full ledger breakdown and running total |
| `ledger list` | All ledger entries with optional filters |

---

## 13. Testing Strategy

25 pytest tests in `test_time_off.py`, all using `tmp_path` for isolated store instances.

Coverage areas:

| Test Group | What's Covered |
|---|---|
| Overlap validation | `PolicyVersionOverlap`, `AssignmentOverlap` |
| Charging logic | Working day counting, holiday exclusion, partial-day, invalid intervals |
| Balance rules | `DisallowNegative`, `AllowNegative` with floor, unlimited skip |
| Request lifecycle | Submit, approve, deny, cancel, double-transition guard |
| Accrual types | `PerTimeAccrual` scheduled, `PerWorkedTimeAccrual` via payroll |
| Idempotency | Duplicate scheduled accrual, duplicate payroll event |
| Carryover | Capped, uncapped, `NoCarryover` rejection |
| Expiration | `ExpireAfterNewYear`, already-expired guard |
| Tenure bands | Band selection at 0 days, 365 days, 1825 days |
| CLI JSON mode | Envelope shape, error exit code |
| Demo | `demo` command completes without error |

---

## 14. Known Tradeoffs & Out-of-Scope

### Acknowledged Tradeoffs

| Area | MVP Choice | Production Alternative |
|---|---|---|
| Storage | Full-file JSON rewrite | Database with row-level transactions |
| Concurrency | None (single-user CLI) | Optimistic locking, transaction isolation |
| `CarryFractionForward` | Simplified as `RoundDown` | Track fractional minutes per employee |
| Timezones | Naive/UTC dates | Timezone-aware scheduling per employee locale |
| Auth | `approver_id` is a plain string | Real identity service, RBAC |
| Overlapping requests | Not detected | Validate no two approved requests overlap in time |
| Accrual scheduling | Manual CLI trigger | Cron job, event bus subscription |
| Carryover & expiration | Manual CLI trigger | Automated year-end job |

### Out of Scope

- Web UI / REST API
- Database backend
- Async processing
- Pay rate calculations
- Real authentication/authorization
- Overlapping request detection
- Multi-timezone scheduling
- Pay stub integration (only hours-worked accrual, not pay calculations)

---

## 15. Demo Scenario

The `demo` command seeds and runs this scenario:

| Step | What |
|---|---|
| Seed | Company "Warp Inc.", employees Alice (8hr/day, joined 2025-01-15) and Bob (6hr/day, joined 2026-03-01) |
| Policies | Vacation v1 (PerTime, 20 days/yr, 1yr tenure band → 25 days), Sick v1 (PerWorked, 1hr/day, AutoApprove), Flex (Unlimited) |
| Assignments | Alice → all three; Bob → Vacation + Sick |
| Holiday | July 4, 2026 (Independence Day) |
| Accrual | Run yearly Vacation accrual as of 2026-01-01 |
| Payroll | Alice: 7200 min worked → Sick accrual |
| Alice request | Vacation July 1–7, 2026 (4 working days; July 4 excluded) → Approved |
| Bob accrual | Run Vacation accrual as of 2026-08-01 |
| Bob request | Vacation Aug 1–3, 2026 → Cancelled |
| Policy update | Vacation v2 effective 2027-01-01 (25 days/yr) |
