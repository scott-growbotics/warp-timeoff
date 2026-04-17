# Warp Employee Time Off Tracking System

A complete, interview-quality MVP for Warp's "Employee Time Off Tracking System" take-home. Tracks employee time off with versioned policies, append-only ledger-derived balances, and full auditability.

**Python 3.12+** | Functional/immutable style | Algebraic data types | Structural pattern matching

## Design Alignment with Warp Requirements

| Warp Requirement | Implementation |
|---|---|
| Policy storage | Versioned `PolicyVersion` with effective date ranges |
| Request storage | `TimeOffRequest` with status FSM, linked to policy version |
| Balance derivation | `fold_balance()` over append-only `LedgerEntry` stream |
| Time-based accrual | `PerTimeAccrual` with configurable period and proration |
| Hours-worked accrual | `PerWorkedTimeAccrual` via payroll integration |
| Employee requests | `request submit` with full-day or partial-day intervals |
| Admin approvals | `RequiresAdminApproval` mode with approve/deny/cancel |
| Balance updates | Ledger entries: Credit, Reserve, Release, Debit, Expire |
| What if accrual settings change? | New `PolicyVersion` — old requests reference their original version |
| Negative balances allowed? | `AllowNegative(floor_minutes)` vs `DisallowNegative()` — configurable per policy |
| Mid-period joins? | `ActiveDaysFraction` proration in `compute_time_accrual()` |

## Architecture

```
Domain ADTs (frozen dataclasses, no kind tags)
    ↓
Pure Functions (no I/O, pattern-matched)
    ↓
Services (command-driven, Result-returning)
    ↓
Repository (JSON files, serialize at boundary)
    ↓
CLI (Typer — construct Cmd, call service, emit)
```

**Key properties:**
- **Append-only ledger** — Balance is never stored; always derived by folding entries
- **Result ADT** — Domain errors are values (`Ok | Err`), not exceptions
- **No `kind` fields** — Python `match/case` dispatches on class; `"type"` only in JSON
- **Frozen dataclasses** — All domain types immutable; mutations via `dataclasses.replace()`
- **NewTypes** — Semantic wrappers prevent ID mixups at zero runtime cost

## File Structure

| File | Purpose |
|---|---|
| `requirements.txt` | typer, rich, pytest |
| `README.md` | This file |
| `time_off.py` | Single-file implementation: domain → logic → repos → services → CLI |
| `test_time_off.py` | 25 pytest tests covering all domain rules and workflows |

Single-file rationale: maximizes reviewer convenience — no import chasing, Cmd+F covers everything.

## Setup

```bash
cd warp-timeoff
pip install -r requirements.txt
```

## Quick Start

```bash
python time_off.py init --reset
python time_off.py demo
```

The `demo` command seeds realistic data and runs a 20-step scenario showcasing all core flows.

## Commands (21)

| Command | Description |
|---|---|
| `init [--reset]` | Initialize data directory |
| `demo` | Seed data + run end-to-end scenario |
| `employee list` | List all employees |
| `employee show` | Show employee details |
| `policy list` | List all policy versions |
| `policy create-version` | Create a new policy version |
| `policy assign` | Assign a policy version to an employee |
| `holiday add` | Add a company holiday |
| `holiday list` | List holidays |
| `accrual run-scheduled` | Run time-based accrual for a date |
| `payroll process` | Process payroll event for worked-time accrual |
| `request submit` | Submit a time-off request |
| `request approve` | Approve a pending request |
| `request deny` | Deny a pending request |
| `request cancel` | Cancel a pending request |
| `request list` | List requests with optional filters |
| `request show` | Show request details |
| `balance summary` | Show all category balances for an employee |
| `balance show` | Show balance for a specific category |
| `balance explain` | Show balance with full ledger breakdown |
| `ledger list` | List ledger entries with optional filters |

All commands support `--mode json` for machine-readable output and `--store-dir PATH` for custom data location.

## Key Scenarios

### Policy Changes
New policy versions create a new `PolicyVersion` with a future effective date. Existing requests retain their original `policy_version_id` for historical explainability.

### Negative Balances
Configurable per policy: `DisallowNegative()` rejects requests that would go below zero. `AllowNegative(floor_minutes=-960)` allows going negative down to a floor.

### Mid-Period Joins
`ActiveDaysFraction` proration computes `amount * active_days / total_days` when an employee joins mid-period.

### Custom Work Hours
`EmployeeWorkConfig(minutes_per_day=360, working_days=(0,1,2,3,4))` supports 6-hour days, 4-day weeks, etc.

### Holidays
`ExcludeCompanyHolidays` skips holidays when computing charged minutes. `CountCompanyHolidays` counts them.

### Carryover & Expiration
`Carryover(cap_minutes=2400, ExpireAfterNewYear(90))` carries over up to 2400 minutes, expiring April 1 of the next year.

### Worked-Time Accrual
`payroll process` models what would be an `on_payroll_processed` event handler in production. Idempotent via `event_id`.

## JSON Output

All commands support `--mode json` with a stable envelope:

```json
{
  "ok": true,
  "command": "balance.show",
  "data": { "credited_minutes": 9600, "available_minutes": 7200, ... },
  "errors": [],
  "meta": { "version": "0.1.0" }
}
```

Error responses use exit code 2 with structured error details.

## Testing

```bash
pytest -v
```

25 tests covering: overlap validation, charging logic, balance rules, request lifecycle (submit/approve/deny/cancel), accrual types, idempotency, carryover, expiration, tenure bands, CLI JSON mode, and demo completion.

## Tradeoffs

- **Full-file JSON rewrite** — Acceptable for MVP; production would use a database
- **No concurrent access** — Single-user CLI; production needs transactions/locking
- **CarryFractionForward simplified** — Treated as RoundDown; documented limitation
- **No timezone handling** — All dates naive/UTC; production needs timezone-aware scheduling
- **No auth** — ApproverId is a plain string; production needs real identity
- **No overlapping request detection** — Could be added as a validation in `submit`

## Out of Scope

Web UI, database backend, async processing, pay rate calculations, overlapping request detection, timezone complexity, real authentication/authorization.
