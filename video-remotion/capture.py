"""
Drives the real `time_off.py` CLI to (a) seed a realistic scenario and
(b) capture each scene's commands-and-outputs into `src/scenes.json`
for the Remotion composition.

Only real `python time_off.py <command>` invocations are recorded.
No bash glue, no jq, no shell pipes — every `cmd` line in scenes.json
is a shell-copy-pasteable invocation of the CLI.

Re-run after any CLI change to refresh the video.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # warp-timeoff/
OUT = Path(__file__).resolve().parent / "src" / "scenes.json"


# ── CLI runner ──────────────────────────────────────────────────────────────
def run(*args: str) -> dict:
    """Run `python time_off.py <args>` in JSON mode (setup, not captured)."""
    res = subprocess.run(
        ["python", "time_off.py", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode not in (0, 2):
        sys.stderr.write(f"[capture] FAILED rc={res.returncode}: {' '.join(args)}\n")
        sys.stderr.write(res.stderr or res.stdout)
        sys.exit(res.returncode)

    cmd = "python time_off.py " + " ".join(_fmt(a) for a in args)
    return {"cmd": cmd, "out": res.stdout.rstrip(), "_json": res.stdout}


def _fmt(arg: str) -> str:
    return f'"{arg}"' if " " in arg else arg


def show(*args: str) -> dict:
    """Run in pretty mode for display; piggy-back JSON sidecar on stderr.

    The rendered ANSI/unicode output lands in `out` (→ scenes.json), while the
    parseable JSON lands in `_json` so we can still extract IDs for subsequent
    commands. Exactly one subprocess call — no double mutation.
    """
    res = subprocess.run(
        ["python", "time_off.py", "--format", "pretty", "--json-sidecar", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode not in (0, 2):
        sys.stderr.write(f"[capture] FAILED rc={res.returncode}: {' '.join(args)}\n")
        sys.stderr.write(res.stderr or res.stdout)
        sys.exit(res.returncode)
    # Pretty-printed command line drops the sidecar flag — that's an internal
    # detail; viewers should see a clean `--format pretty` invocation.
    shown = "python time_off.py " + " ".join(_fmt(a) for a in args) + " --format pretty"
    return {"cmd": shown, "out": res.stdout.rstrip(), "_json": res.stderr}


def _id(result: dict, *keys: str) -> str:
    """Pull a value out of a captured command's JSON sidecar."""
    data = json.loads(result["_json"])["data"]
    for k in keys:
        data = data[k]
    return data


def _sanitize(scenes: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Drop internal keys (e.g. `_json`) before writing to disk."""
    return {k: [{"cmd": s["cmd"], "out": s["out"]} for s in v] for k, v in scenes.items()}


# ── 1. Seed the world (hidden — not captured) ───────────────────────────────
def seed() -> dict:
    run("init", "True")
    run("company-add", "acme", "Acme Corp")

    run("employee-add", "emp_alice", "acme", "Alice Chen", "2026-01-01")
    run("employee-add", "emp_bob", "acme", "Bob Patel", "2026-01-01", "360")
    run("employee-add", "emp_cleo", "acme", "Cleo Nguyen", "2026-07-01")

    run("holiday-add", "acme", "2026-07-03", "Independence Day (obs)")
    run("holiday-add", "acme", "2026-11-26", "Thanksgiving")
    run("holiday-add", "acme", "2026-12-25", "Christmas")

    # Vacation: per-time, 9600 min/yr, carryover cap 2400, 90-day expiry
    vac = run("policy-create-per-time", "acme", "Vacation", "Vacation", "2026-01-01", "9600", "yearly", "True", "0", "2400", "90", "admin")
    # Sick: per-worked, earn 60 min per 1440 worked, allow negative to 480
    sick = run("policy-create-per-worked", "acme", "Sick", "Sick", "2026-01-01", "60", "1440", "480", "auto")
    # Wellness: unlimited
    wel = run("policy-create-unlimited", "acme", "Wellness", "Wellness", "2026-01-01", "auto")

    vac_id, sick_id, wel_id = _id(vac, "policy_id"), _id(sick, "policy_id"), _id(wel, "policy_id")

    for p in (vac_id, sick_id, wel_id):
        run("policy-assign", "emp_alice", p, "2026-01-01")

    run("policy-assign", "emp_bob", vac_id, "2026-01-01")
    run("policy-assign", "emp_cleo", vac_id, "2026-07-01")

    run("accrual-run", "2026-01-01")
    run("accrual-run", "2026-07-01")

    run("payroll-process", "emp_alice", "Sick", "86400", "2026-03-31", "pay_2026_q1")

    # Request spans July 3 (Independence Day obs) — charged 4 days, not 5
    r1 = run("request-submit-full", "emp_alice", "Vacation", "2026-07-01", "2026-07-07", "Summer trip")
    req1_id = _id(r1, "id")
    run("request-approve", req1_id, "admin_sam")

    run("request-submit-partial", "emp_alice", "Sick", "2026-05-14", "540", "780", "Doctor appointment")
    run("request-submit-full", "emp_alice", "Wellness", "2026-10-15", "None", "Mental health day")

    # Publish v2 of Vacation: bump to 11520 min/yr effective 2027
    run("policy-publish-per-time", vac_id, "2027-01-01", "11520", "yearly", "True", "0", "2400", "90", "admin")

    return {"vac_id": vac_id, "sick_id": sick_id, "wel_id": wel_id}


# ── 2. Capture each scene's displayed commands ──────────────────────────────
def scenes(ids: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}

    out["policies"] = [show("policies")]
    out["groupings"] = [show("assignments")]
    out["accrual"] = [show("grants")]

    # lifecycle: submit → reserved → approve → committed — all LIVE, real IDs
    initial = show("balance-show", "emp_alice", "Vacation")
    submit = show("request-submit-full", "emp_alice", "Vacation", "2026-12-14", "2026-12-18", "Holiday break")
    req_id = _id(submit, "id")
    reserved = show("balance-show", "emp_alice", "Vacation")
    approve = show("request-approve", req_id, "admin_sam")
    committed = show("balance-show", "emp_alice", "Vacation")
    out["lifecycle"] = [initial, submit, reserved, approve, committed]

    out["edges"] = [show("requests")]
    out["auditability"] = [show("versions")]

    return out


def main() -> int:
    ids = seed()
    raw = scenes(ids)
    data = {"scenes": _sanitize(raw)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2))
    total = sum(len(v) for v in data["scenes"].values())
    print(f"Wrote {OUT}  ({len(data['scenes'])} scenes, {total} captured commands)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
