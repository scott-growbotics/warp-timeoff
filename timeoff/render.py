"""Rich terminal rendering — tables, panels, formatters."""

from __future__ import annotations

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .models import *

console = Console()


# ── Formatters ────────────────────────────────────────────────────────────────


def _hrs(m: int) -> str:
    neg = m < 0
    m = abs(m)
    h, mm = divmod(m, 60)
    s = f"{h}h" if mm == 0 else f"{h}h{mm:02d}"
    return ("-" + s) if neg else s


def _sid(id_: str, n: int = 14) -> str:
    return id_ if len(id_) <= n else id_[: n - 1] + "…"


def _interval_str(iv) -> str:
    match iv:
        case FullDays(start=s, end=e):
            return f"{s.isoformat()} → {e.isoformat()}"
        case PartialDay(date=d, start_minute=sm, end_minute=em):
            return f"{d.isoformat()}  {sm // 60:02d}:{sm % 60:02d}–{em // 60:02d}:{em % 60:02d}"


def _chip(status) -> str:
    match status:
        case Pending():
            return "[yellow]⏸ Pending[/]"
        case Approved():
            return "[green]✓ Approved[/]"
        case Denied():
            return "[red]✗ Denied[/]"
        case Cancelled():
            return "[dim]○ Cancelled[/]"
        case Reserved():
            return "[yellow]◌ Reserved[/]"
        case Committed():
            return "[green]● Committed[/]"
        case Released():
            return "[dim]○ Released[/]"
    return type(status).__name__


def _source(src) -> str:
    match src:
        case AccruedGrant():
            return "[blue]◆ Accrued[/]"
        case PayrollGrant():
            return "[magenta]◆ Payroll[/]"
        case CarriedGrant():
            return "[cyan]◆ Carried[/]"


# ── Primitives ────────────────────────────────────────────────────────────────


def _table(columns: list[tuple[str, dict]], rows, footer: str | None = None):
    t = Table(box=box.ROUNDED)
    for name, kw in columns:
        t.add_column(name, **kw)
    for r in rows:
        t.add_row(*[str(c) for c in r])
    console.print(t)
    if footer:
        console.print(f"  [dim]{footer}[/]")


def _panel(title: str, lines: list[str], width: int = 80):
    console.print(Panel("\n".join(lines), title=f"[bold]{title}[/]", width=width, box=box.ROUNDED))


# ── Per-command renderers ─────────────────────────────────────────────────────


def _r_companies(cs):
    _table([("ID", {"style": "dim"}), ("NAME", {"style": "bold"})], [(c.id, c.name) for c in cs])


def _r_employees(es):
    days = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
    _table(
        [
            ("ID", {"style": "dim"}),
            ("NAME", {"style": "bold"}),
            ("COMPANY", {}),
            ("JOINED", {}),
            ("HOURS", {"style": "cyan"}),
            ("DAYS", {}),
        ],
        [
            (
                _sid(e.id),
                e.name,
                e.company_id,
                e.joined_on.isoformat(),
                f"{e.minutes_per_day // 60}h/day",
                "·".join(days[d] for d in e.working_days),
            )
            for e in es
        ],
    )


def _r_holidays(hs):
    _table([("COMPANY", {}), ("DATE", {}), ("NAME", {"style": "bold"})], [(h.company_id, h.date.isoformat(), h.name) for h in hs])


def _r_policies(ps):
    _table(
        [("ID", {"style": "dim"}), ("NAME", {"style": "bold"}), ("CATEGORY", {})],
        [(_sid(p.id), p.name, p.category) for p in ps],
        footer=f"{len(ps)} polic{'y' if len(ps) == 1 else 'ies'}",
    )


def _r_versions(vs, snap):
    by_pol = {p.id: p for p in snap.policies}

    def accrual(body):
        match body.accrual:
            case Unlimited():
                return "[cyan]Unlimited[/]"
            case PerTime(amount=a, period=p, proration=pr):
                return f"{_hrs(a)}/{p}{' [dim]prorate[/]' if pr else ''}"
            case PerWorked(earn=e, per_worked=pw):
                return f"{_hrs(e)} per {_hrs(pw)} worked"

    def neg(body):
        match body.negative:
            case Disallow():
                return "[dim]—[/]"
            case Allow(floor=f):
                return f"[yellow]−{_hrs(f)}[/]"

    def co(body):
        match body.carryover:
            case NoCarryover():
                return "[dim]—[/]"
            case Carryover(cap=cap, expires_after_days=d):
                parts = [f"{_hrs(cap)} cap" if cap else "uncapped"]
                if d:
                    parts.append(f"[dim]{d}d expiry[/]")
                return " · ".join(parts)

    def window(v):
        end = v.effective_end.isoformat() if v.effective_end else "[dim]ongoing[/]"
        return f"{v.effective_start.isoformat()} → {end}"

    def appr(body):
        return "[green]auto[/]" if body.approval == "auto" else "[yellow]admin[/]"

    _table(
        [("VER", {"style": "bold"}), ("POLICY", {}), ("ACCRUAL", {}), ("NEG", {}), ("CARRYOVER", {}), ("APPR", {}), ("EFFECTIVE", {})],
        [
            (
                f"v{v.version}",
                by_pol[v.policy_id].name if v.policy_id in by_pol else _sid(v.policy_id),
                accrual(v.body),
                neg(v.body),
                co(v.body),
                appr(v.body),
                window(v),
            )
            for v in vs
        ],
    )


def _r_assignments(asn, snap):
    by_pol = {p.id: p for p in snap.policies}
    _table(
        [("EMPLOYEE", {"style": "dim"}), ("POLICY", {"style": "bold"}), ("EFFECTIVE", {}), ("ENDS", {})],
        [
            (
                a.employee_id,
                by_pol[a.policy_id].name if a.policy_id in by_pol else _sid(a.policy_id),
                a.effective_start.isoformat(),
                a.effective_end.isoformat() if a.effective_end else "[dim]ongoing[/]",
            )
            for a in asn
        ],
    )


def _r_grants(gs):
    _table(
        [
            ("GRANT", {"style": "dim"}),
            ("EMPLOYEE", {}),
            ("CATEGORY", {}),
            ("AMOUNT", {"justify": "right", "style": "bold"}),
            ("SOURCE", {}),
            ("GRANTED", {}),
            ("EXPIRES", {}),
        ],
        [
            (
                _sid(g.id),
                g.employee_id,
                g.category,
                _hrs(g.minutes),
                _source(g.source),
                g.granted_on.isoformat(),
                g.expires_on.isoformat() if g.expires_on else "[dim]never[/]",
            )
            for g in gs
        ],
    )


def _r_requests(rs):
    _table(
        [
            ("REQUEST", {"style": "dim"}),
            ("EMPLOYEE", {}),
            ("CATEGORY", {}),
            ("INTERVAL", {}),
            ("CHARGE", {"justify": "right"}),
            ("STATUS", {}),
            ("REASON", {}),
        ],
        [
            (
                _sid(r.id),
                r.employee_id,
                r.category,
                _interval_str(r.interval),
                _hrs(r.charged),
                _chip(r.status),
                f"[dim]{r.reason}[/]" if r.reason else "[dim]—[/]",
            )
            for r in rs
        ],
    )


def _r_consumptions(cs):
    _table(
        [
            ("CONSUMPTION", {"style": "dim"}),
            ("GRANT", {"style": "dim"}),
            ("REQUEST", {"style": "dim"}),
            ("AMOUNT", {"justify": "right", "style": "bold"}),
            ("STATUS", {}),
        ],
        [(_sid(c.id), _sid(c.grant_id, 12), _sid(c.request_id, 12), _hrs(c.minutes), _chip(c.status)) for c in cs],
    )


def _r_balance(b):
    total = b.earned or 1
    pct = int(100 * b.available / total) if b.earned else 0
    filled = pct * 22 // 100
    bar = f"[green]{'█' * filled}[/][dim]{'░' * (22 - filled)}[/]"
    _panel(
        "Balance",
        [
            f"[bold]{b.employee_id}[/]  ·  [cyan]{b.category}[/]",
            "",
            "[dim]Available[/]",
            f"{bar}  [bold]{_hrs(b.available)}[/]  of  [dim]{_hrs(b.earned)}[/]  ({pct}%)",
            "",
            f"[yellow]◌[/] Reserved  {_hrs(b.reserved):>6s}     [green]●[/] Committed {_hrs(b.committed):>6s}",
        ],
    )


def _r_request_receipt(title, r):
    lines = [
        f"[dim]{r.id}[/]",
        "",
        f"[bold]{r.employee_id}[/]  ·  [cyan]{r.category}[/]",
        f"{_interval_str(r.interval)}   [bold]{_hrs(r.charged)}[/]",
    ]
    if r.reason:
        lines.append(f"Reason   [dim]{r.reason}[/]")
    lines += ["", f"Status   {_chip(r.status)}"]
    if isinstance(r.status, (Approved, Denied)):
        lines.append(f"By       {r.status.approver}  at  {r.status.at:%Y-%m-%d %H:%M}")
    _panel(title, lines)


def _r_grant_receipt(title, g):
    _panel(
        title,
        [
            f"[dim]{g.id}[/]",
            "",
            f"[bold]{g.employee_id}[/]  ·  [cyan]{g.category}[/]",
            f"Amount   [bold]{_hrs(g.minutes)}[/]",
            f"Source   {_source(g.source)}",
            f"Granted  {g.granted_on.isoformat()}",
            f"Expires  {g.expires_on.isoformat() if g.expires_on else '[dim]never[/]'}",
        ],
    )


def _r_created(title, obj):
    lines = []
    for f in sorted(obj.__dataclass_fields__):
        v = getattr(obj, f, None)
        if callable(v) or isinstance(v, tuple) or v is None:
            continue
        if f == "id":
            lines.insert(0, f"ID      [dim]{v}[/]")
        elif f == "name":
            lines.append(f"Name    [bold]{v}[/]")
        elif isinstance(v, date):
            lines.append(f"{f:8s}{v.isoformat()}")
        elif isinstance(v, (int, str)):
            lines.append(f"{f:8s}{v}")
    _panel(title, lines, width=72)


# ── Dispatch ──────────────────────────────────────────────────────────────────

_RENDERERS: dict[str, object] = {
    "Init": lambda v, s: _panel(
        "Init", ["[bold]Store initialized[/]", "", f"Reset   {'[green]yes[/]' if v.get('reset') else '[dim]no[/]'}"], width=60
    ),
    "Demo": lambda v, s: _panel("Demo", ["[bold]Demo seeded.[/]"], width=60),
    "Companies": lambda v, s: _r_companies(v),
    "Employees": lambda v, s: _r_employees(v),
    "Holidays": lambda v, s: _r_holidays(v),
    "Policies": lambda v, s: _r_policies(v),
    "PolicyVersions": lambda v, s: _r_versions(v, s),
    "Versions": lambda v, s: _r_versions(v, s),  # alias — prefer PolicyVersions
    "Assignments": lambda v, s: _r_assignments(v, s),
    "Requests": lambda v, s: _r_requests(v),
    "Grants": lambda v, s: _r_grants(v),
    "Consumptions": lambda v, s: _r_consumptions(v),
    "ShowBalance": lambda v, s: _r_balance(v),
    "SubmitFullDays": lambda v, s: _r_request_receipt("Request Submitted", v),
    "SubmitPartialDay": lambda v, s: _r_request_receipt("Request Submitted", v),
    "ApproveRequest": lambda v, s: _r_request_receipt("Request Approved", v),
    "DenyRequest": lambda v, s: _r_request_receipt("Request Denied", v),
    "CancelRequest": lambda v, s: _r_request_receipt("Request Cancelled", v),
    "RunAccrual": lambda v, s: (
        _panel("Accrual", ["[dim]No new grants.[/]"]) if not v else (_r_grants(v), console.print(f"  [dim]{len(v)} new grant(s)[/]"))
    ),
    "ApplyCarryover": lambda v, s: (
        _panel("Carryover", ["[dim]No carryover applicable.[/]"]) if v is None else _r_grant_receipt("Carryover Grant", v)
    ),
    "ProcessPayroll": lambda v, s: _r_grant_receipt("Payroll Grant", v),
    "AddCompany": lambda v, s: _r_created("Company Added", v),
    "AddEmployee": lambda v, s: _r_created("Employee Added", v),
    "AddHoliday": lambda v, s: _r_created("Holiday Added", v),
    "CreateUnlimited": lambda v, s: _r_created("Policy Created (v1)", v),
    "CreatePerTime": lambda v, s: _r_created("Policy Created (v1)", v),
    "CreatePerWorked": lambda v, s: _r_created("Policy Created (v1)", v),
    "PublishPerTime": lambda v, s: _r_created("Policy Published", v),
    "AssignPolicy": lambda v, s: _r_created("Policy Assigned", v),
}


def render_pretty(cmd: str, value, snap: Snapshot) -> None:
    if r := _RENDERERS.get(cmd):
        r(value, snap)
    else:
        _panel(cmd, [f"[dim](no renderer)[/]", str(value)])


def render_pretty_error(cmd: str, e: DomainError) -> None:
    _panel(f"Error  ·  {e.code}", [f"[dim]$ {cmd}[/]", "", f"[red]{e}[/]"])
