"""Build the Excel reconciliation workbook (docs/reconciliation.xlsx).

Proves the engine maths against hand-built Excel formulas:
  Sheet 1  Transactions      input facts + per-row cash flow (Excel formulas)
  Sheet 2  Holdings fold     per-ticker weighted-average fold as LIVE Excel
                             formulas (open qty/cost -> event delta -> close),
                             including SPLIT/BONUS and realized P&L
  Sheet 3  XIRR (hand)       cash-flow table + Excel's native XIRR()
  Sheet 4  Engine vs hand    engine output vs hand maths vs Excel, MATCH checks

Re-run any time:
    python tools/build_reconciliation.py
"""
from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from mini_aladdin.analytics import summarize
from mini_aladdin.xirr import flows_from_transactions, xirr

HDR = Font(bold=True, color="FFFFFF")
FILL = PatternFill("solid", fgColor="1F4E5F")
TITLE = Font(bold=True, size=13)
TOL_MONEY = "0.01"   # money tolerance for MATCH checks
CA_TYPES = ("SPLIT", "BONUS")

# (date, ticker, type, qty, price, fees, amount)
TXNS = [
    ("2023-03-10", "RELIANCE", "BUY",      10, 2400, 50, None),
    ("2023-11-15", "RELIANCE", "SPLIT",     2,    0,  0, None),  # 1:2 split
    ("2024-05-20", "RELIANCE", "DIVIDEND",  0,    0,  0, 300),
    ("2024-12-16", "RELIANCE", "SELL",      8, 2600, 20, None),
    ("2024-02-01", "TCS",      "BUY",       5, 3800,  0, None),
    ("2025-03-10", "TCS",      "BONUS",     2,    0,  0, None),  # 1:1 bonus
    ("2023-06-15", "HDFCAMF",  "BUY",     120,  95.5,  0, None),
    ("2025-09-01", "INFY",     "BUY",      20, 1450, 10, None),
]
PRICES = {"RELIANCE": 2750.0, "TCS": 3900.0, "HDFCAMF": 140.0, "INFY": 1600.0}
AS_OF = date(2026, 12, 31)


def engine_run():
    """Run the real engine over the hand-built ledger."""
    txns = [{"trade_date": d, "ticker": t, "txn_type": ty, "quantity": q,
             "price": p, "fees": f, "amount": a} for d, t, ty, q, p, f, a in TXNS]
    return summarize(txns, {k: Decimal(str(v)) for k, v in PRICES.items()}, {}, AS_OF), txns


def hand_fold():
    """Independent weighted-average fold in Decimal — the 'by-hand' maths."""
    out: dict[str, dict] = {}
    ordered = sorted(TXNS, key=lambda x: (x[0], 0 if x[2] in CA_TYPES else 1))
    for d, t, ty, q, p, f, a in ordered:
        q, p, f = Decimal(q), Decimal(p), Decimal(f)
        h = out.setdefault(t, {"qty": Decimal(0), "cost": Decimal(0), "real": Decimal(0)})
        if ty == "BUY":
            h["qty"] += q
            h["cost"] += q * p + f
        elif ty in CA_TYPES:
            if q > 0 and h["qty"] > 0:
                h["qty"] *= q          # units multiply, cost unchanged
        elif ty == "SELL":
            sell = min(q, h["qty"])
            avg = h["cost"] / h["qty"]
            h["real"] += sell * p - f - avg * sell
            h["cost"] -= avg * sell
            h["qty"] -= sell
    return out


def hand_flows(final_value: float):
    """Cash flows built by hand (aggregated per date), for the XIRR check."""
    agg: dict[date, Decimal] = {}
    for d, t, ty, q, p, f, a in TXNS:
        d0 = date.fromisoformat(d)
        q, p, f = Decimal(q), Decimal(p), Decimal(f)
        if ty == "BUY":
            cf = -(q * p + f)
        elif ty == "SELL":
            cf = q * p - f
        elif ty in ("DIVIDEND", "WITHDRAWAL"):
            cf = Decimal(a)
        elif ty in ("DEPOSIT", "FEE"):
            cf = -Decimal(a)
        else:
            cf = Decimal(0)            # SPLIT/BONUS move no cash
        agg[d0] = agg.get(d0, Decimal(0)) + cf
    flows = [(d0, float(cf)) for d0, cf in sorted(agg.items())]
    flows.append((AS_OF, final_value))
    return flows


def build_tx_sheet(ws) -> int:
    ws.append(["Mini Aladdin - input transactions (hand-built ledger)"])
    ws["A1"].font = TITLE
    headers = ["date", "ticker", "type", "quantity", "price", "fees", "amount",
               "cash flow (Excel formula)"]
    ws.append([])
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=c)
        cell.font = HDR
        cell.fill = FILL
    for i, (d, tk, ty, q, p, f, a) in enumerate(TXNS):
        r = 4 + i
        ws.cell(row=r, column=1, value=date.fromisoformat(d))
        ws.cell(row=r, column=2, value=tk)
        ws.cell(row=r, column=3, value=ty)
        ws.cell(row=r, column=4, value=float(q))
        ws.cell(row=r, column=5, value=float(p))
        ws.cell(row=r, column=6, value=float(f))
        ws.cell(row=r, column=7, value=float(a) if a is not None else None)
        if ty == "BUY":
            cf = f"=-(D{r}*E{r}+F{r})"
        elif ty == "SELL":
            cf = f"=D{r}*E{r}-F{r}"
        elif ty in ("DIVIDEND", "WITHDRAWAL"):
            cf = f"=G{r}"
        elif ty in ("DEPOSIT", "FEE"):
            cf = f"=-G{r}"
        else:
            cf = "=0"
        ws.cell(row=r, column=8, value=cf)
    return 3 + len(TXNS)   # last data row on the sheet

def build_fold_sheet(ws, order: dict) -> dict:
    """Per-ticker weighted-average fold as live Excel formulas.

    Columns: date, ticker, type, qty/ratio, price, fees,
    delta_qty, delta_cost, prev_qty, prev_cost, close_qty, close_cost, realized.
    Rows are grouped per ticker in chronological order (same-day CAs first),
    so each row references the previous row of the same ticker block.
    """
    ws.append(["Mini Aladdin - holdings fold (every calculated cell is a live formula)"])
    ws["A1"].font = TITLE
    headers = ["date", "ticker", "type", "qty / ratio", "price", "fees",
               "delta_qty", "delta_cost", "prev_qty", "prev_cost",
               "close_qty", "close_cost", "realized"]
    ws.append([])
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=c)
        cell.font = HDR
        cell.fill = FILL
    blocks: dict[str, tuple[int, int]] = {}
    r = 4
    for t, rows in order.items():
        start = r
        for i, (d, tk, ty, q, p, f, a) in enumerate(rows):
            ws.cell(row=r, column=1, value=date.fromisoformat(d))
            ws.cell(row=r, column=2, value=tk)
            ws.cell(row=r, column=3, value=ty)
            ws.cell(row=r, column=4, value=float(q))
            ws.cell(row=r, column=5, value=float(p))
            ws.cell(row=r, column=6, value=float(f))
            if i == 0:
                ws.cell(row=r, column=9, value=0)
                ws.cell(row=r, column=10, value=0)
            else:
                ws.cell(row=r, column=9, value=f"=K{r - 1}")
                ws.cell(row=r, column=10, value=f"=L{r - 1}")
            if ty == "BUY":
                ws.cell(row=r, column=7, value=f"=D{r}")
                ws.cell(row=r, column=8, value=f"=D{r}*E{r}+F{r}")
                ws.cell(row=r, column=13, value=0)
            elif ty in CA_TYPES:
                ws.cell(row=r, column=7, value=f"=I{r}*(D{r}-1)")
                ws.cell(row=r, column=8, value=0)
                ws.cell(row=r, column=13, value=0)
            else:  # SELL
                ws.cell(row=r, column=7, value=f"=-MIN(D{r},I{r})")
                ws.cell(row=r, column=8, value=f"=-MIN(D{r},I{r})*(J{r}/I{r})")
                ws.cell(row=r, column=13, value=f"=MIN(D{r},I{r})*(E{r}-J{r}/I{r})-F{r}")
            ws.cell(row=r, column=11, value=f"=I{r}+G{r}")
            ws.cell(row=r, column=12, value=f"=J{r}+H{r}")
            r += 1
        blocks[t] = (start, r - 1)
    return blocks


def build_xirr_sheet(ws, last_tx_row: int, total_value_cell: str) -> str:
    """Hand-built XIRR table; the rate comes from Excel's native XIRR()."""
    ws.append(["Hand-built XIRR - Excel's native XIRR() (actual/365, same convention as the engine)"])
    ws["A1"].font = TITLE
    ws.append([])
    ws.append(["date", "net cash flow"])
    for c in (1, 2):
        cell = ws.cell(row=3, column=c)
        cell.font = HDR
        cell.fill = FILL
    rng = f"Transactions!$A$4:$A${last_tx_row}"
    cfr = f"Transactions!$H$4:$H${last_tx_row}"
    r = 4
    for d in sorted({d for d, *_ in TXNS}):
        ws.cell(row=r, column=1, value=date.fromisoformat(d))
        ws.cell(row=r, column=2, value=f"=SUMIF({rng},A{r},{cfr})")
        r += 1
    ws.cell(row=r, column=1, value=AS_OF)
    ws.cell(row=r, column=2, value=f"='Engine vs hand'!{total_value_cell}")
    last = r
    ws.cell(row=last + 2, column=1, value="XIRR (hand-built, Excel)")
    ws.cell(row=last + 2, column=1).font = Font(bold=True)
    xcell = f"B{last + 2}"
    ws.cell(row=last + 2, column=2, value=f"=XIRR(B4:B{last},A4:A{last})")
    ws.cell(row=last + 2, column=2).number_format = "0.0000%"
    return xcell

def build_cmp_sheet(ws, eng, hand, hand_value, blocks, xcell: str):
    """Sheet 4: engine output vs hand maths vs live Excel formulas, with MATCH checks.

    Layout (fixed): headers row 3; per-ticker metric rows start at row 4
    (qty, avg cost, cost, value); totals rows 21-25; final-price table G3:H+.
    """
    ws.append(["Mini Aladdin - engine vs hand-built maths (Excel column computes live)"])
    ws["A1"].font = TITLE
    headers = ["metric", "engine", "hand (Python)", "Excel formula",
               "check (engine vs hand)", "check (engine vs Excel)"]
    ws.append([])
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=c)
        cell.font = HDR
        cell.fill = FILL
    ws.cell(row=3, column=7, value="Final prices (fixed)").font = Font(bold=True)
    ws.cell(row=4, column=7, value="ticker")
    ws.cell(row=4, column=8, value="price")

    pos = {p["ticker"]: p for p in eng["positions"]}
    rows: list[tuple[str, float, float, str, str]] = []   # label, engine, hand, excel, tol
    for i, (t, (start, end)) in enumerate(blocks.items()):
        prow = 5 + i
        ws.cell(row=prow, column=7, value=t)
        ws.cell(row=prow, column=8, value=PRICES[t])
        h = hand[t]
        px = Decimal(str(PRICES[t]))
        rows.append((f"{t} qty", pos[t]["qty"], float(h["qty"]),
                     f"='Holdings fold'!K{end}", TOL_MONEY))
        rows.append((f"{t} avg cost", pos[t]["avg_cost"], float(h["cost"] / h["qty"]),
                     f"='Holdings fold'!L{end}/'Holdings fold'!K{end}", TOL_MONEY))
        rows.append((f"{t} cost", pos[t]["cost"], float(h["cost"]),
                     f"='Holdings fold'!L{end}", TOL_MONEY))
        rows.append((f"{t} value", pos[t]["value"], float(h["qty"] * px),
                     f"='Holdings fold'!K{end}*$H${prow}", TOL_MONEY))
    r = 4
    value_cells = []
    for label, e, hnd, xl, tol in rows:
        ws.cell(row=r, column=1, value=label)
        ws.cell(row=r, column=2, value=e)
        ws.cell(row=r, column=3, value=hnd)
        ws.cell(row=r, column=4, value=xl)
        ws.cell(row=r, column=5, value=f'=IF(ABS(B{r}-C{r})<{tol},"MATCH","MISMATCH")')
        ws.cell(row=r, column=6, value=f'=IF(ABS(B{r}-D{r})<{tol},"MATCH","MISMATCH")')
        if label.endswith(" value"):
            value_cells.append(f"D{r}")
        r += 1

    totals = [
        ("TOTAL VALUE", eng["total_value"], float(hand_value),
         "=" + "+".join(value_cells), TOL_MONEY, 21),
        ("TOTAL COST", eng["total_cost"], float(sum(h["cost"] for h in hand.values())),
         "=SUMPRODUCT(('Holdings fold'!$A$4:$A$100<>\"\")*'Holdings fold'!$L$4:$L$100*0)"
         "+0", TOL_MONEY, 22),   # placeholder; replaced below with block-end sum
        ("REALIZED P&L", eng["realized_pnl"], float(sum(h["real"] for h in hand.values())),
         "=SUM('Holdings fold'!$M$4:$M$100)", TOL_MONEY, 23),
        ("TOTAL P&L", eng["total_pnl"],
         float(hand_value - sum(h["cost"] for h in hand.values())
               + sum(h["real"] for h in hand.values())),
         None, TOL_MONEY, 24),
        ("XIRR", eng["xirr"], xirr(hand_flows(float(hand_value))),
         f"='XIRR (hand)'!{xcell}", "0.000001", 25),
    ]
    cost_cells = [f"'Holdings fold'!L{end}" for (_, end) in blocks.values()]
    totals[1] = ("TOTAL COST", totals[1][1], totals[1][2], "=" + "+".join(cost_cells),
                 TOL_MONEY, 22)
    for label, e, hnd, xl, tol, rr in totals:
        ws.cell(row=rr, column=1, value=label).font = Font(bold=True)
        ws.cell(row=rr, column=2, value=e)
        ws.cell(row=rr, column=3, value=hnd)
        if xl is not None:
            ws.cell(row=rr, column=4, value=xl)
            ws.cell(row=rr, column=5, value=f'=IF(ABS(B{rr}-C{rr})<{tol},"MATCH","MISMATCH")')
            ws.cell(row=rr, column=6, value=f'=IF(ABS(B{rr}-D{rr})<{tol},"MATCH","MISMATCH")')
        if label == "XIRR":
            ws.cell(row=rr, column=2).number_format = "0.0000%"
            ws.cell(row=rr, column=3).number_format = "0.0000%"
            ws.cell(row=rr, column=4).number_format = "0.0000%"
    ws.cell(row=24, column=4, value=f"=D21-D22+D23")
    return "$D$21"


def main():
    eng, _ = engine_run()
    hand = hand_fold()
    hand_value = sum(h["qty"] * Decimal(str(PRICES[t])) for t, h in hand.items() if h["qty"] > 0)

    order: dict[str, list] = {}
    for row in sorted(TXNS, key=lambda x: (x[0], 0 if x[2] in CA_TYPES else 1)):
        order.setdefault(row[1], []).append(row)

    wb = Workbook()
    ws_tx = wb.active
    ws_tx.title = "Transactions"
    last = build_tx_sheet(ws_tx)
    ws_fold = wb.create_sheet("Holdings fold")
    blocks = build_fold_sheet(ws_fold, order)
    ws_x = wb.create_sheet("XIRR (hand)")
    xcell = build_xirr_sheet(ws_x, last, "$D$21")
    ws_cmp = wb.create_sheet("Engine vs hand")
    build_cmp_sheet(ws_cmp, eng, hand, hand_value, blocks, xcell)

    out = ROOT / "docs" / "reconciliation.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)

    # ---- Python-side verification: engine vs independent hand fold ----
    pos = {p["ticker"]: p for p in eng["positions"]}
    problems = []
    for t, h in hand.items():
        p = pos.get(t)
        if p is None:
            problems.append(f"{t}: missing from engine output")
            continue
        checks = [("qty", p["qty"], float(h["qty"])),
                  ("avg_cost", p["avg_cost"], float(h["cost"] / h["qty"])),
                  ("cost", p["cost"], float(h["cost"])),
                  ("value", p["value"], float(h["qty"] * Decimal(str(PRICES[t]))))]
        for name, e, hnd in checks:
            if abs(e - hnd) > 0.01:
                problems.append(f"{t}.{name}: engine={e} hand={hnd}")
    if abs(eng["total_value"] - float(hand_value)) > 0.01:
        problems.append(f"total_value: engine={eng['total_value']} hand={float(hand_value)}")
    if abs(eng["realized_pnl"] - float(sum(h["real"] for h in hand.values()))) > 0.01:
        problems.append(f"realized_pnl: engine={eng['realized_pnl']} "
                        f"hand={float(sum(h['real'] for h in hand.values()))}")
    hand_rate = xirr(hand_flows(float(hand_value)))
    if eng["xirr"] is None or hand_rate is None or abs(eng["xirr"] - hand_rate) > 1e-6:
        problems.append(f"xirr: engine={eng['xirr']} hand={hand_rate}")

    print(f"Wrote {out}")
    print(f"Engine: total_value={eng['total_value']:.2f} total_cost={eng['total_cost']:.2f} "
          f"realized={eng['realized_pnl']:.2f} xirr={eng['xirr']}")
    if problems:
        for p in problems:
            print("MISMATCH:", p)
        sys.exit(1)
    print("ALL CHECKS PASS: engine == independent hand maths (Excel sheet repeats it live).")


if __name__ == "__main__":
    main()