# Reconciliation — engine maths vs hand-built Excel

The portfolio maths is validated against a hand-built ledger reproduced as **live
Excel formulas**, so anyone can open `docs/reconciliation.xlsx` and audit every
calculation without trusting the code.

## How to reproduce

```powershell
python tools/build_reconciliation.py   # rebuilds docs/reconciliation.xlsx
```

The script runs the real engine over a fixed hand-built ledger (8 transactions
across 4 securities, including a 1:2 SPLIT, a 1:1 BONUS, a DIVIDEND and a SELL),
then compares engine output against an independent Decimal fold implemented in
the same script. It exits non-zero on any mismatch.

## Workbook layout

| Sheet            | What it proves                                                                 |
|------------------|-------------------------------------------------------------------------------|
| `Transactions`   | Input facts. Column H computes each row's cash flow as an Excel formula.       |
| `Holdings fold`  | Per-ticker weighted-average fold as live formulas: open qty/cost → event delta → close, with SPLIT/BONUS folding (`prev_qty × (ratio − 1)`), average-cost sells and realized P&L. |
| `XIRR (hand)`    | Cash-flow table (SUMIF over `Transactions`) + Excel's native `XIRR()`.        |
| `Engine vs hand` | Engine value vs hand maths vs Excel formula side by side, with `MATCH`/`MISMATCH` checks (tolerance 0.01 for money, 1e-6 for rates). |

## Verified results (2027-01-02)

| Metric        | Engine        | Hand (Excel formulas) | Check  |
|---------------|---------------|-----------------------|--------|
| Total value   | 120,800.00    | 120,800.00            | MATCH  |
| Total cost    | 73,900.00     | 73,900.00             | MATCH  |
| Realized P&L  | 11,160.00     | 11,160.00             | MATCH  |
| XIRR          | 24.0489 %     | 24.0489 %             | MATCH (Δ ≈ 2 × 10⁻⁹) |
| Per-ticker qty / avg cost / cost / value | — | — | all MATCH |

Corporate-action semantics proven in the same workbook:

- **SPLIT 1:2** — 10 units → 20, total cost unchanged, average cost per unit halves;
  a later sell of 8 units realizes P&L against the *post-split* average cost.
- **BONUS 1:1** — 5 units → 10, cost unchanged.
- Both are **zero cash flows** in the XIRR table (they move no money).

## Conventions

- Money in `Decimal`; XIRR convention: outflows negative, inflows positive,
  terminal portfolio value on the valuation date; actual/365 day count
  (same as Excel's `XIRR`).
- Same-day corporate actions fold **before** trades (ex-date basis).