# Demo video — `video-remotion/`

Product demo video for the Warp Employee Time Off Tracking take-home.
Built with [Remotion](https://www.remotion.dev/) and driven by **real** CLI output.

- `capture.py` — runs a sequence of real `python time_off.py` commands to seed a
  scenario and record the commands + JSON outputs into `src/scenes.json`.
- `src/` — the Remotion composition: a `<Terminal>` that types each command
  and reveals its captured output, a section chip, captions, and title cards.
- `out/demo.mp4` — the rendered video (1920×1080, 30 fps, ~2 min).

Every terminal command shown in the video is an unmodified invocation of
`python time_off.py`. No shell glue, no jq, no filtering — just the CLI.

## Regenerate

```bash
cd video-remotion
npm install
npm run build            # capture scenes, then render
```

Or step by step:

```bash
npm run capture          # refresh src/scenes.json from the live CLI
npm run studio           # interactive preview at http://localhost:3000
npm run render           # render out/demo.mp4
```

## Narrative (six product-focused sections)

| # | Title | What it shows |
|---|---|---|
| 1 | Flexible Policies | Unlimited, per-time, per-hours-worked accrual in one system |
| 2 | Arbitrary Groupings | Any subset of employees on any subset of policies |
| 3 | Accrual | AccruedGrant from the policy, PayrollGrant from payroll, proration for mid-year joiners |
| 4 | Request → Approve → Balance | Live submit → reserved → approve → committed |
| 5 | Auditability | Every consumption recorded; policy versioning keeps history |
| 6 | Edge Cases & Integration | Custom hours, holidays, partial days, negative floor, carryover, JSON output |
