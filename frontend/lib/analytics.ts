// Client-side mirror of src/mini_aladdin/analytics.py (kept identical in behavior)
export type Txn = {
  id?: string; trade_date: string; ticker: string; txn_type: string;
  quantity: number | string; price: number | string; fees: number | string;
  amount: number | string | null; currency?: string;
};
export type Security = { ticker: string; name?: string; sector?: string; asset_type?: string; currency?: string };

const D = (v: any) => Number(v || 0);

export const CORPORATE_ACTION_TYPES = new Set(["SPLIT", "BONUS"]);

export function buildHoldings(txns: Txn[]) {
  const out: Record<string, { qty: number; cost: number; realized: number }> = {};
  // Chronological order; same-day SPLIT/BONUS apply before trades (ex-date basis).
  const sorted = [...txns].sort((a, b) => {
    const d = String(a.trade_date).localeCompare(String(b.trade_date));
    if (d !== 0) return d;
    const ca = (tx: Txn) => (CORPORATE_ACTION_TYPES.has(String(tx.txn_type).toUpperCase()) ? 0 : 1);
    return ca(a) - ca(b);
  });
  for (const tx of sorted) {
    const t = tx.ticker.toUpperCase();
    const h = (out[t] ??= { qty: 0, cost: 0, realized: 0 });
    const qty = D(tx.quantity), price = D(tx.price), fees = D(tx.fees);
    const type = tx.txn_type.toUpperCase();
    if (type === "BUY") {
      h.qty += qty;
      h.cost += qty * price + fees;
    } else if (type === "SPLIT" || type === "BONUS") {
      // quantity is the ratio applied to existing units (2 = 1:2 split or 1:1 bonus).
      // Units multiply; total cost is unchanged, so average cost per unit falls.
      if (h.qty > 0 && qty > 0) h.qty *= qty;
    } else if (type === "SELL") {
      if (h.qty > 0) {
        const avg = h.cost / h.qty;
        const sellQty = Math.min(qty, h.qty);
        h.realized += sellQty * price - fees - avg * sellQty;
        h.cost -= avg * sellQty;
        h.qty -= sellQty;
      }
    }
  }
  return out;
}

export function xnpv(rate: number, flows: { d: string; cf: number }[]) {
  const d0 = new Date(flows.reduce((m, f) => (f.d < m ? f.d : m), flows[0].d)).getTime();
  return flows.reduce((s, f) => {
    const days = (new Date(f.d).getTime() - d0) / 86400000;
    return s + f.cf / Math.pow(1 + rate, days / 365);
  }, 0);
}

export function xirr(flows: { d: string; cf: number }[]): number | null {
  if (flows.length < 2) return null;
  if (!flows.some(f => f.cf < 0) || !flows.some(f => f.cf > 0)) return null;
  if (new Set(flows.map(f => f.d)).size < 2) return null;
  let rate = 0.1;
  for (let i = 0; i < 100; i++) {
    const f = xnpv(rate, flows);
    const h = 1e-6;
    const df = (xnpv(rate + h, flows) - xnpv(rate - h, flows)) / (2 * h);
    if (Math.abs(f) < 1e-9) return rate;
    if (!isFinite(f) || df === 0) break;
    const next = rate - f / df;
    if (next <= -0.999999 || !isFinite(next)) break;
    rate = next;
  }
  let lo = -0.99, hi = 10;
  let flo = xnpv(lo, flows), fhi = xnpv(hi, flows);
  if (!isFinite(flo) || !isFinite(fhi) || flo * fhi > 0) return null;
  for (let i = 0; i < 200; i++) {
    const mid = (lo + hi) / 2;
    const fm = xnpv(mid, flows);
    if (Math.abs(fm) < 1e-9) return mid;
    if (flo * fm <= 0) { hi = mid; fhi = fm; } else { lo = mid; flo = fm; }
  }
  return (lo + hi) / 2;
}

export type Summary = {
  as_of: string; total_value: number; total_cost: number; unrealized_pnl: number;
  realized_pnl: number; total_pnl: number; xirr: number | null; stale_prices: string[];
  positions: { ticker: string; qty: number; avg_cost: number; cost: number; price: number | null;
    value: number | null; unrealized_pnl: number | null; sector: string; asset_type: string }[];
  allocation: { by_sector: Record<string, number>; by_asset_class: Record<string, number> };
};

export function summarize(txns: Txn[], prices: Record<string, number>, secs: Record<string, Security>): Summary {
  const holdings = buildHoldings(txns);
  const stale: string[] = [];
  let totalValue = 0, totalCost = 0, realized = 0;
  const positions: Summary["positions"] = [];
  for (const [ticker, h] of Object.entries(holdings)) {
    realized += h.realized;
    if (h.qty <= 1e-12) continue;
    const px = prices[ticker];
    let value: number | null = null;
    if (px === undefined) stale.push(ticker);
    else { value = h.qty * px; totalValue += value; }
    totalCost += h.cost;
    const sec = secs[ticker] || {};
    positions.push({
      ticker, qty: h.qty, avg_cost: h.cost / h.qty, cost: h.cost,
      price: px ?? null, value,
      unrealized_pnl: value === null ? null : value - h.cost,
      sector: sec.sector || "Unknown", asset_type: sec.asset_type || "stock",
    });
  }
  const bySector: Record<string, number> = {}, byAsset: Record<string, number> = {};
  if (totalValue > 0) for (const p of positions) {
    if (p.value === null) continue;
    bySector[p.sector] = (bySector[p.sector] || 0) + p.value / totalValue;
    byAsset[p.asset_type] = (byAsset[p.asset_type] || 0) + p.value / totalValue;
  }
  const today = new Date().toISOString().slice(0, 10);
  const flows: { d: string; cf: number }[] = [];
  for (const tx of txns) {
    const qty = D(tx.quantity), price = D(tx.price), fees = D(tx.fees);
    const type = tx.txn_type.toUpperCase();
    if (type === "BUY") flows.push({ d: tx.trade_date, cf: -(qty * price + fees) });
    else if (type === "SELL") flows.push({ d: tx.trade_date, cf: qty * price - fees });
    else if (type === "DIVIDEND" || type === "WITHDRAWAL") flows.push({ d: tx.trade_date, cf: D(tx.amount) });
    else if (type === "DEPOSIT" || type === "FEE") flows.push({ d: tx.trade_date, cf: -D(tx.amount) });
  }
  flows.push({ d: today, cf: totalValue });
  return {
    as_of: today, total_value: totalValue, total_cost: totalCost,
    unrealized_pnl: totalValue - totalCost, realized_pnl: realized,
    total_pnl: totalValue - totalCost + realized, xirr: xirr(flows),
    stale_prices: stale, positions, allocation: { by_sector: bySector, by_asset_class: byAsset },
  };
}
