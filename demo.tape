# Warp Employee Time Off Tracking System — Demo Video
# Renders with: vhs demo.tape
# Install: brew install vhs

Output demo.mp4
Output demo.gif

Set FontSize 16
Set Width 1400
Set Height 900
Set Theme "Catppuccin Mocha"
Set TypingSpeed 40ms
Set Padding 20
Set WindowBar Colorful
Set WindowBarSize 40

# ── Title card ──────────────────────────────────────────────────

Type "# Warp Employee Time Off Tracking System"
Sleep 1.5s
Ctrl+L

# ── 1. Initialize ──────────────────────────────────────────────

Type "python time_off.py init --reset"
Enter
Sleep 1.5s

# ── 2. Run the full demo scenario ──────────────────────────────
# The demo command seeds company, employees, policies,
# runs accruals, submits/approves requests — all 20 steps.

Type "python time_off.py demo"
Enter
Sleep 8s

# ── 3. Explore: Alice's balance summary ────────────────────────

Type "python time_off.py balance show --employee-id emp_alice --category Vacation"
Enter
Sleep 3s

# ── 4. Balance explanation (audit trail) ───────────────────────

Type "python time_off.py balance explain --employee-id emp_alice --category Vacation"
Enter
Sleep 4s

# ── 5. Full ledger — the append-only audit log ─────────────────

Type "python time_off.py ledger list --employee-id emp_alice --category Vacation"
Enter
Sleep 4s

# ── 6. Request list — see all requests ─────────────────────────

Type "python time_off.py request list"
Enter
Sleep 3s

# ── 7. JSON mode — structured output for integrations ──────────

Type "python time_off.py balance show --employee-id emp_alice --category Vacation --mode json"
Enter
Sleep 3s

Type "python time_off.py ledger list --employee-id emp_alice --mode json | python -m json.tool | head -40"
Enter
Sleep 4s

# ── 8. Tests ────────────────────────────────────────────────────

Type "pytest test_time_off.py -v --tb=short 2>&1 | tail -35"
Enter
Sleep 8s

# ── Closing ─────────────────────────────────────────────────────

Sleep 2s
Type "# Done! Versioned policies, append-only ledger, derived balances."
Enter
Sleep 3s
