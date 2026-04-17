# Time-Off Tracking — System Architecture

## Quick Start

```bash
pip install -e .                                 # installs pydantic, tyro, rich
timeoff demo                                     # seed demo data
timeoff --format pretty snapshot policy_versions # pretty-print PolicyVersion rows
timeoff --format pretty ledger show-balance alice vacation
timeoff --format json snapshot requests          # machine-readable JSON
```

Re-run `timeoff demo` after any code changes to reset state.

## File Layout

```
timeoff/
├── models.py    — Domain types: ADTs, records, Snapshot, errors, Ledger
├── ops.py       — Pure operations: stateless functions over domain types
├── infra.py     — Store (CRUD repository), serde (TypeAdapter), services
├── render.py    — Rich terminal rendering: tables, panels, formatters
├── main.py      — Commands, dispatch, demo seeding, wiring, entry point
└── __main__.py  — python -m timeoff entry
```

## Dependency Graph

```mermaid
graph TD
    main["main.py<br/><i>commands · dispatch · wiring</i>"]
    render["render.py<br/><i>rich tables · panels</i>"]
    infra["infra.py<br/><i>Store · services</i>"]
    ops["ops.py<br/><i>pure operations</i>"]
    models["models.py<br/><i>ADTs · records · errors</i>"]

    main --> render
    main --> infra
    render --> models
    infra --> models
    infra --> ops
    ops --> models

    style models fill:#e1f5fe
    style ops fill:#e8f5e9
    style infra fill:#fff3e0
    style render fill:#fce4ec
    style main fill:#f3e5f5
```

Arrows point inward — `models.py` imports nothing, `ops.py` imports only models,
`infra.py` imports models + ops. No circular dependencies.

## Layer Responsibilities (SOLID)

| File | Responsibility | Changes when… |
|------|---------------|---------------|
| `models.py` | Domain types — ADTs, entity records, Snapshot, errors, Ledger | Business concepts change (new leave type, new status) |
| `ops.py` | Pure domain logic — charge calculation, lifecycle transitions, balance, grant factories, snapshot queries | Business rules change (proration formula, carryover logic) |
| `infra.py` | Persistence (Store) + orchestration (services) | Storage format changes, service workflow changes |
| `render.py` | Terminal display — Rich tables, panels, formatters | Display preferences change |
| `main.py` | CLI wiring — command definitions, dispatch, demo data, JSON output | CLI surface changes (new command, flag) |

**Single Responsibility:** Each file has exactly one reason to change.
**Dependency Inversion:** Services call pure `ops` functions with `store.snapshot()` — domain logic never depends on infrastructure.

## Domain Model

### ADTs (Algebraic Data Types)

Sum types modeled as Python union types. Pattern matching provides exhaustive dispatch.

```mermaid
graph LR
    subgraph "Accrual (how time is earned)"
        Unlimited
        PerTime["PerTime<br/>amount · period · proration"]
        PerWorked["PerWorked<br/>earn · per_worked"]
    end

    subgraph "Lifecycle (request status)"
        Pending --> Approved
        Pending --> Denied
        Pending --> Cancelled
    end

    subgraph "ConsumptionStatus"
        Reserved --> Committed
        Reserved --> Released
    end
```

Each union is discriminated **structurally** — pydantic infers the type from which
fields are present. No `"type"` tag needed because field sets are disjoint.

### Entity Relationships

```mermaid
erDiagram
    Company ||--o{ Employee : employs
    Company ||--o{ Holiday : observes
    Company ||--o{ Policy : defines

    Policy ||--o{ PolicyVersion : versions
    PolicyVersion ||--|| PolicyBody : contains

    Employee ||--o{ Assignment : assigned
    Assignment }o--|| Policy : references

    Employee ||--o{ Request : submits
    Request }o--|| PolicyVersion : under

    Employee ||--o{ Grant : receives
    Grant ||--o{ Consumption : consumed_by
    Request ||--o{ Consumption : reserves
```

### Snapshot — The Single Root Type

All state lives in one `Snapshot` dataclass — 9 tuple fields, one per entity type.
This is the only thing that gets serialized to disk (`state.json`).

```mermaid
graph TD
    Snapshot --> companies["companies: tuple[Company, ...]"]
    Snapshot --> employees["employees: tuple[Employee, ...]"]
    Snapshot --> holidays["holidays: tuple[Holiday, ...]"]
    Snapshot --> policies["policies: tuple[Policy, ...]"]
    Snapshot --> policy_versions["policy_versions: tuple[PolicyVersion, ...]"]
    Snapshot --> assignments["assignments: tuple[Assignment, ...]"]
    Snapshot --> requests["requests: tuple[Request, ...]"]
    Snapshot --> grants["grants: tuple[Grant, ...]"]
    Snapshot --> consumptions["consumptions: tuple[Consumption, ...]"]
```

## Data Flow

### Request Submission

```mermaid
sequenceDiagram
    participant CLI as main.py
    participant Svc as RequestService
    participant Ops as ops.py
    participant Store as Store

    CLI->>Svc: submit("alice", "vacation", FullDays(...))
    Svc->>Store: snapshot()
    Store-->>Svc: Snapshot
    Svc->>Ops: find_employee(snap, "alice")
    Svc->>Ops: active_policy_for(snap, "alice", "vacation", date)
    Svc->>Ops: charge(interval, employee, ...)
    Svc->>Ops: initial_status("auto", ts)
    Svc->>Ops: reserve_consumptions(ledger, body, charged, ...)
    Svc->>Store: save(request)
    Svc->>Store: save_all(consumptions)
    Svc-->>CLI: Request
```

### CLI Pipeline

```mermaid
graph LR
    argv["CLI args"] --> tyro["tyro.cli()"]
    tyro --> cmd["Command dataclass"]
    cmd --> dispatch["execute(cmd, domain)"]
    dispatch --> services["Service method"]
    services --> store["Store.flush()"]
    store --> json_file["state.json"]
    dispatch --> output{"--format?"}
    output -->|pretty| rich["Rich tables/panels"]
    output -->|json| stdout["JSON to stdout"]
```

## Persistence

Single JSON file (`data/state.json`). Load once at startup, flush once after command completes.

- **Serde:** Pydantic `TypeAdapter(Snapshot)` — handles all nested types, dates, union discrimination
- **Union discrimination:** Structural (field-set based), not tagged. `{"amount": 9600, "period": "yearly"}` → `PerTime`, `{}` → `Unlimited`
- **Atomicity:** If a command raises `DomainError`, `flush()` is never called — no corrupted state

## External Dependencies

| Dependency | Purpose | Replaces |
|-----------|---------|----------|
| `pydantic` | Dataclass validation + `TypeAdapter` serde | Custom `to_dict`/`from_dict` (~40 lines) |
| `tyro` | CLI parsing from union of dataclasses | argparse boilerplate |
| `rich` | Terminal tables, panels, colored markup | Custom ANSI rendering (~200 lines) |

Everything else is stdlib (`dataclasses`, `datetime`, `json`, `uuid`, `pathlib`).

## CLI Interface

Global flags come before the subcommand:

```bash
python -m timeoff [--store-path PATH] [--format json|pretty] [--json-sidecar] COMMAND
```

| Flag | Default | Purpose |
|------|---------|---------|
| `--store-path` | `./data/state.json` | Path to state file |
| `--format` | `json` | Output format: `json` (machine) or `pretty` (Rich tables) |
| `--json-sidecar` | false | With `--format pretty`, also emit JSON on stderr |

### Commands

**Setup:** `init`, `demo`
**Org:** `company-add`, `employee-add`, `holiday-add`
**Policy:** `policy-create-unlimited`, `policy-create-per-time`, `policy-create-per-worked`, `policy-publish-per-time`, `policy-assign`
**Requests:** `request-submit-full`, `request-submit-partial`, `request-approve`, `request-deny`, `request-cancel`
**Ledger:** `accrual-run`, `accrual-carryover`, `payroll-process`, `balance-show`
**Queries:** `companies`, `employees`, `holidays`, `policies`, `versions`, `assignments`, `requests`, `grants`, `consumptions`
