"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis } from "recharts";
import { supabase } from "../lib/supabase";

/* ------------------------------------------------------------------ */
/* constants                                                           */
/* ------------------------------------------------------------------ */
const NIFTY = "^NSEI";

/** Static metadata for known tickers. Region groups them in the picker. */
const TICKER_META: Record<string, { label: string; region: string; tip: string }> = {
  "^NSEI":     { label: "NIFTY 50",           region: "India",    tip: "India's benchmark equity index — the reference for Indian equity market performance." },
  "^BSESN":    { label: "SENSEX",             region: "India",    tip: "Bombay Stock Exchange's benchmark index — one of the oldest equity indices, tracking 30 major Indian companies." },
  "^NSEBANK":  { label: "NIFTY Bank",         region: "India",    tip: "NIFTY 50 index of banking stocks — tracks the performance of India's banking sector." },
  "^INDIAVIX": { label: "India VIX",          region: "India",    tip: "Volatility index for the Indian market — the market's expectation of near-term volatility, often called the fear index." },
  "^GSPC":     { label: "S&P 500",            region: "United States", tip: "US large-cap equity benchmark. Its session closes around 01:30 IST after India's close, so the most recent completed US session before India opens is the prior night's move." },
  "^IXIC":     { label: "Nasdaq Composite",   region: "United States", tip: "US technology-heavy equity index — heavily weighted toward large-cap growth and technology stocks." },
  "^DJI":      { label: "Dow Jones",          region: "United States", tip: "US blue-chip equity index — 30 large, established US companies, price-weighted." },
  "^VIX":      { label: "CBOE VIX",           region: "United States", tip: "CBOE Volatility Index — the market's expectation of US equity volatility over the next 30 days, often called the fear index. Spikes usually mark risk-off episodes." },
  "^RUT":      { label: "Russell 2000",       region: "United States", tip: "US small-cap equity benchmark — tracks the performance of 2000 small-cap US companies." },
  "^FTSE":     { label: "FTSE 100",           region: "United Kingdom", tip: "UK's benchmark equity index — 100 largest companies listed on the London Stock Exchange." },
  "^GDAXI":    { label: "DAX",                region: "Germany",  tip: "Germany's benchmark equity index — 40 major German companies, performance-weighted." },
  "^FCHI":     { label: "CAC 40",             region: "France",   tip: "France's benchmark equity index — 40 major French companies listed on Euronext Paris." },
  "^STOXX50E": { label: "EURO STOXX 50",      region: "Eurozone", tip: "Eurozone equity benchmark — 50 blue-chip companies from the eurozone, designed to represent the euro area's equity market." },
  "^KS11":     { label: "KOSPI",              region: "South Korea", tip: "South Korea's benchmark equity index — tracks the Korea Composite Stock Price Index on the Korea Exchange." },
  "000001.SS": { label: "Shanghai Composite", region: "China",    tip: "China's benchmark equity index — Shanghai Stock Exchange Composite Index, covering all stocks listed on Shanghai." },
  "^AXJO":     { label: "ASX 200",            region: "Australia", tip: "Australia's benchmark equity index — 200 largest companies on the Australian Securities Exchange." },
  "^STI":      { label: "STI (Singapore)",    region: "Singapore", tip: "Singapore's benchmark equity index — Straits Times Index, tracking 30 largest companies on SGX." },
  "^N225":     { label: "Nikkei 225",         region: "Japan",    tip: "Japan's benchmark equity index — 225 leading companies on the Tokyo Stock Exchange, price-weighted." },
  "^HSI":      { label: "Hang Seng",          region: "Hong Kong", tip: "Hong Kong's benchmark equity index — 82 largest companies listed on HKEX." },
  "USDINR=X":  { label: "USD/INR",            region: "Macro",    tip: "Rupee price of one US dollar. A rising number means the rupee has weakened against the dollar." },
  "EURUSD=X":  { label: "EUR/USD",            region: "Macro",    tip: "US dollar price of one euro. A rising number means the dollar has strengthened against the euro." },
  "USDJPY=X":  { label: "USD/JPY",            region: "Macro",    tip: "Japanese yen price of one US dollar. A rising number means the dollar has strengthened against the yen." },
  "DX-Y.NYB":  { label: "US dollar index",    region: "Macro",    tip: "US dollar index — a weighted average of the dollar against a basket of major currencies, measuring broad dollar strength." },
  "^TNX":      { label: "US 10Y yield (x10)", region: "Macro",    tip: "US 10-year Treasury yield multiplied by 10 — a benchmark for global risk-free rates and a key input for equity valuation." },
  "BZ=F":      { label: "Brent crude",        region: "Macro",    tip: "Brent crude oil futures — the global benchmark for oil pricing, especially relevant for India as a major oil importer." },
  "GLD":       { label: "Gold (GLD ETF)",     region: "Macro",    tip: "SPDR Gold Shares ETF — tracks the price of gold, a traditional safe-haven asset and hedge against market stress." },
  "USO":       { label: "WTI Oil (USO ETF)",  region: "Macro",    tip: "United States Oil Fund ETF — tracks the price of WTI crude oil, the US benchmark for oil pricing." },
};

const WINDOWS = [
  { label: "60d", days: 60, tip: "60 trading days (~3 months). Responsive to regime changes but noisier." },
  { label: "252d", days: 252, tip: "252 trading days (~1 year). Smoother and more stable, but slower to reflect a changing relationship." },
];

const ALIGNS = [
  { key: "same", label: "Same-day", tip: "Compares returns recorded on the same calendar date in both markets." },
  { key: "lag", label: "Lagged", tip: "Compares each India trading day with the most recent completed session of the other market strictly before it — the overnight information available before India opens. Market holidays leave gaps; nothing is forward-filled." },
];

const GAP_PERIODS = [
  { label: "1Y", days: 252 },
  { label: "3Y", days: 756 },
  { label: "All", days: 0 },
];

const num = (n: number | null | undefined, d = 2) => n == null ? "—" : n.toFixed(d);
const pctSigned = (n: number | null | undefined, d = 2) =>
  n == null ? "—" : (n >= 0 ? "+" : "") + (n * 100).toFixed(d) + "%";

function Info({ text, side }: { text: string; side?: "left" | "right" }) {
  return (
    <span className={"info" + (side === "left" ? " info-left" : side === "right" ? " info-right" : "")} tabIndex={0} role="note" aria-label={text} data-tip={text}>i</span>
  );
}

function fmtTime(iso: string | null | undefined) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return d.toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  } catch { return ""; }
}

/* ------------------------------------------------------------------ */
/* analytics (client mirror of mini_aladdin/global_markets.py)         */
/* ------------------------------------------------------------------ */
type PriceRow = { ticker: string; date: string; open: number | null; close: number | null };
type ReportRow = {
  id: number; run_at: string; job: string; ok: boolean; rows_upserted: number;
  failed_tickers: string[]; flags: any[]; report: string | null;
};
type Pair = { date: string; x: number; y: number };
type CorrPoint = { date: string; v: number | null };
type GapPoint = { date: string; gap: number; us: number };

/** Daily log returns; a missing/invalid close breaks the chain (never fabricate). */
function logReturns(rows: PriceRow[]): Map<string, number> {
  const out = new Map<string, number>();
  let prev: number | null = null;
  for (const r of rows) {
    const c = r.close;
    if (c == null || !Number.isFinite(c) || c <= 0) { prev = null; continue; }
    if (prev != null && prev > 0) out.set(r.date, Math.log(c / prev));
    prev = c;
  }
  return out;
}

/** Pairs (India return, other return) on the same date. */
function sameDayPairs(nifty: Map<string, number>, other: Map<string, number>): Pair[] {
  const out: Pair[] = [];
  for (const [d, x] of nifty) {
    const y = other.get(d);
    if (y != null) out.push({ date: d, x, y });
  }
  return out;
}

/** Pairs (India return on d, other return on the latest session strictly before d). */
function laggedPairs(nifty: Map<string, number>, other: Map<string, number>): Pair[] {
  const otherDates = Array.from(other.keys()).sort();
  const out: Pair[] = [];
  let j = -1;
  for (const [d, x] of nifty) {
    while (j + 1 < otherDates.length && otherDates[j + 1] < d) j++;
    if (j < 0) continue;
    const y = other.get(otherDates[j]);
    if (y != null) out.push({ date: d, x, y });
  }
  return out;
}

/** Rolling Pearson correlation over aligned pairs; null until the window is full. */
function rollingCorr(pairs: Pair[], window: number): CorrPoint[] {
  const out: CorrPoint[] = [];
  const n = pairs.length;
  for (let i = 0; i < n; i++) {
    if (i < window - 1) { out.push({ date: pairs[i].date, v: null }); continue; }
    let mx = 0, my = 0;
    for (let k = i - window + 1; k <= i; k++) { mx += pairs[k].x; my += pairs[k].y; }
    mx /= window; my /= window;
    let cov = 0, vx = 0, vy = 0;
    for (let k = i - window + 1; k <= i; k++) {
      const dx = pairs[k].x - mx, dy = pairs[k].y - my;
      cov += dx * dy; vx += dx * dx; vy += dy * dy;
    }
    out.push({ date: pairs[i].date, v: vx > 0 && vy > 0 ? cov / Math.sqrt(vx * vy) : null });
  }
  return out;
}

function lastNonNull(series: CorrPoint[]): number | null {
  for (let i = series.length - 1; i >= 0; i--) {
    const v = series[i].v;
    if (v != null && Number.isFinite(v)) return v;
  }
  return null;
}

/** Beta of India returns on lagged other-market returns (cov/var), plus R² and n. */
function betaOf(pairs: Pair[]): { beta: number; r2: number; n: number } | null {
  const n = pairs.length;
  if (n < 2) return null;
  let mx = 0, my = 0;
  for (const p of pairs) { mx += p.x; my += p.y; }
  mx /= n; my /= n;
  let cov = 0, vx = 0, vy = 0;
  for (const p of pairs) {
    const dx = p.x - mx, dy = p.y - my;
    cov += dx * dy; vx += dx * dx; vy += dy * dy;
  }
  if (vx <= 0) return null;
  return { beta: cov / vx, r2: vy > 0 ? (cov * cov) / (vx * vy) : 0, n };
}

function pearson(xs: number[], ys: number[]): number | null {
  const n = xs.length;
  if (n < 2) return null;
  let mx = 0, my = 0;
  for (let i = 0; i < n; i++) { mx += xs[i]; my += ys[i]; }
  mx /= n; my /= n;
  let cov = 0, vx = 0, vy = 0;
  for (let i = 0; i < n; i++) {
    const dx = xs[i] - mx, dy = ys[i] - my;
    cov += dx * dy; vx += dx * dx; vy += dy * dy;
  }
  return vx > 0 && vy > 0 ? cov / Math.sqrt(vx * vy) : null;
}

/** NIFTY open-vs-prev-close gap %, against the prior night's S&P 500 return. */
function gapSeries(niftyRows: PriceRow[], spRets: Map<string, number>): GapPoint[] {
  const spDates = Array.from(spRets.keys()).sort();
  const out: GapPoint[] = [];
  let prevClose: number | null = null;
  let j = -1;
  for (const r of niftyRows) {
    const open = r.open;
    if (prevClose != null && prevClose > 0 && open != null && Number.isFinite(open) && open > 0) {
      while (j + 1 < spDates.length && spDates[j + 1] < r.date) j++;
      if (j >= 0) {
        const us = spRets.get(spDates[j]);
        if (us != null) out.push({ date: r.date, gap: (open - prevClose) / prevClose, us });
      }
    }
    if (r.close != null && Number.isFinite(r.close) && r.close > 0) prevClose = r.close;
  }
  return out;
}

function computeAnalytics(rows: PriceRow[], win: number) {
  if (!rows.length) return null;
  const byTicker: Record<string, PriceRow[]> = {};
  for (const r of rows) (byTicker[r.ticker] ||= []).push(r);
  const niftyRows = (byTicker[NIFTY] || []).slice().sort((a, b) => a.date.localeCompare(b.date));
  if (!niftyRows.length) return null;

  // Compute returns for ALL tickers in the data (not a fixed list)
  const allTickers = Object.keys(byTicker).filter(t => t !== NIFTY);
  const rets: Record<string, Map<string, number>> = {};
  rets[NIFTY] = logReturns(byTicker[NIFTY] || []);
  for (const t of allTickers) rets[t] = logReturns(byTicker[t] || []);
  const niftyRets = rets[NIFTY];

  // Correlation of NIFTY vs each ticker
  const corr: Record<string, { same: number | null; lag: number | null }> = {};
  const seriesMap: Record<string, Record<"same" | "lag", CorrPoint[]>> = {};
  for (const t of allTickers) {
    const other = rets[t];
    const same = sameDayPairs(niftyRets, other);
    const lag = laggedPairs(niftyRets, other);
    const sameSeries = rollingCorr(same, win);
    const lagSeries = rollingCorr(lag, win);
    corr[t] = { same: lastNonNull(sameSeries), lag: lastNonNull(lagSeries) };
    seriesMap[t] = { same: sameSeries, lag: lagSeries };
  }

  // Beta and gap analysis for each ticker
  const betas: Record<string, { beta: number; r2: number; n: number } | null> = {};
  const gapsByTicker: Record<string, GapPoint[]> = {};
  const gapCorrByTicker: Record<string, number | null> = {};
  for (const t of allTickers) {
    betas[t] = betaOf(laggedPairs(niftyRets, rets[t]));
    gapsByTicker[t] = gapSeries(niftyRows, rets[t]);
    const gaps = gapsByTicker[t];
    gapCorrByTicker[t] = gaps.length > 1
      ? pearson(gaps.map(g => g.us), gaps.map(g => g.gap))
      : null;
  }

  const latestDate = rows.reduce((m, r) => r.date > m ? r.date : m, "");
  return {
    start: niftyRows[0].date,
    end: niftyRows[niftyRows.length - 1].date,
    nDays: niftyRows.length,
    latestDate,
    corr, seriesMap, betas, gapsByTicker, gapCorrByTicker,
    allTickers,
  };
}

/* ------------------------------------------------------------------ */
/* chart theme                                                         */
/* ------------------------------------------------------------------ */
function useChart(dark: boolean) {
  return useMemo(() => dark ? {
    tip: { background: "#111111", border: "1px solid #2a2a2a", borderRadius: 8, color: "#f5f5f5", fontSize: 12, boxShadow: "0 10px 28px rgba(0,0,0,.7)" },
    grid: "#181818", axis: "#8f8f8f", axisLine: "#262626", ref: "#3f3f3f",
    accent: "#e5e5e5", surface: "#0a0a0a",
  } : {
    tip: { background: "#ffffff", border: "1px solid #e5e7eb", borderRadius: 8, color: "#111827", fontSize: 12, boxShadow: "0 10px 26px rgba(0,0,0,.10)" },
    grid: "#eef0f3", axis: "#6b7280", axisLine: "#e5e7eb", ref: "#d1d5db",
    accent: "#111827", surface: "#ffffff",
  }, [dark]);
}

function CorrTip({ active, payload, label, chart }: any) {
  if (!active || !payload || payload.length === 0) return null;
  const v = payload[0]?.value;
  return (
    <div style={{ ...chart.tip, padding: "8px 11px" }}>
      <div style={{ color: "var(--muted)", fontSize: 11, marginBottom: 3 }}>{label}</div>
      <div style={{ fontWeight: 600, color: "var(--text)" }}>
        {v == null ? "Window not yet full" : <>Correlation <b>{Number(v).toFixed(2)}</b></>}
      </div>
    </div>
  );
}

function GapTip({ active, payload, chart }: any) {
  if (!active || !payload || payload.length === 0) return null;
  const p = payload[0]?.payload;
  if (!p) return null;
  return (
    <div style={{ ...chart.tip, padding: "8px 11px", minWidth: 160 }}>
      <div style={{ color: "var(--muted)", fontSize: 11, marginBottom: 4 }}>{p.date}</div>
      <div style={{ display: "grid", gap: 2, fontVariantNumeric: "tabular-nums" }}>
        <span>NIFTY gap <b style={{ color: "var(--text)" }}>{(p.gap >= 0 ? "+" : "") + p.gap.toFixed(2)}%</b></span>
        <span style={{ color: "var(--muted)" }}>Prior US session <b style={{ color: "var(--text)" }}>{(p.us >= 0 ? "+" : "") + p.us.toFixed(2)}%</b></span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* fetching                                                            */
/* ------------------------------------------------------------------ */
/** PostgREST caps any single response at 1000 rows on this project. With ~27
 *  tickers × 10y that's ~65k rows — page through with offset until exhausted.
 *  Secondary order on ticker makes pagination deterministic across ties. */
async function fetchAllGlobalPrices(): Promise<PriceRow[]> {
  const PAGE = 1000;
  const out: PriceRow[] = [];
  for (let page = 0; page < 100; page++) {
    const { data, error } = await supabase
      .from("global_prices")
      .select("ticker,date,open,close")
      .order("date")
      .order("ticker")
      .range(page * PAGE, page * PAGE + PAGE - 1);
    if (error) throw error;
    const chunk = (data || []) as PriceRow[];
    out.push(...chunk);
    if (chunk.length < PAGE) break;
  }
  return out;
}

/* ------------------------------------------------------------------ */
/* component                                                           */
/* ------------------------------------------------------------------ */
export default function GlobalMarketsPanel({ dark }: { dark: boolean }) {
  const [win, setWin] = useState(60);
  const [selectedTicker, setSelectedTicker] = useState("^GSPC");
  const [alignKey, setAlignKey] = useState<"same" | "lag">("same");
  const [gapDays, setGapDays] = useState(756);
  const [nonce, setNonce] = useState(0);
  const [rows, setRows] = useState<PriceRow[]>([]);
  const [reports, setReports] = useState<ReportRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reqId = useRef(0);

  useEffect(() => {
    const id = ++reqId.current;
    let cancelled = false;
    (async () => {
      setLoading(true);
      setError(null);
      try {
        const [prices, qr] = await Promise.all([
          fetchAllGlobalPrices(),
          supabase.from("global_quality_reports").select("*").order("run_at", { ascending: false }).limit(20),
        ]);
        if (cancelled || id !== reqId.current) return;
        setRows(prices);
        setReports((qr.data || []) as ReportRow[]);
      } catch (e: any) {
        if (!cancelled && id === reqId.current) {
          setError(e?.message || "Could not load global market data. Check your connection and retry.");
        }
      } finally {
        if (!cancelled && id === reqId.current) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [nonce]);

  const an = useMemo(() => computeAnalytics(rows, win), [rows, win]);
  const chart = useChart(dark);

  const bar = (
    <div className="risk-bar">
      <div className="risk-bar-info">
        {an ? (
          <>
            <span>NIFTY 50 <b>{an.start}</b> → <b>{an.end}</b></span>
            <span className="dot-sep">·</span>
            <span>{an.nDays} trading days</span>
            <span className="dot-sep">·</span>
            <span>{an.allTickers.length} markets</span>
          </>
        ) : (
          <span>{error ? "Global markets" : "Loading global market data…"}</span>
        )}
      </div>
      <div className="risk-controls">
        <select
          value={selectedTicker}
          onChange={e => setSelectedTicker(e.target.value)}
          className="select"
          aria-label="Compare against"
        >
          {an && (() => {
            const byRegion: Record<string, string[]> = {};
            for (const t of an.allTickers) {
              const region = TICKER_META[t]?.region || "Other";
              (byRegion[region] ||= []).push(t);
            }
            return Object.entries(byRegion).map(([region, tickers]) => (
              <optgroup key={region} label={region}>
                {tickers.map(t => (
                  <option key={t} value={t}>{TICKER_META[t]?.label || t}</option>
                ))}
              </optgroup>
            ));
          })()}
        </select>
        <div className="seg" role="group" aria-label="Rolling window">
          {WINDOWS.map(w => (
            <button key={w.days} type="button" className={win === w.days ? "active" : ""}
              onClick={() => setWin(w.days)} title={w.tip}>{w.label}</button>
          ))}
        </div>
        <button type="button" className="btn-ghost" onClick={() => setNonce(n => n + 1)} disabled={loading}>
          {loading ? "Loading…" : "Refresh"}
        </button>
      </div>
    </div>
  );

  if (error) {
    return (
      <>
        {bar}
        <div className="card risk-error">
          <div className="risk-error-head">Global markets data unavailable</div>
          <p className="risk-error-msg">{error}</p>
          <div style={{ marginTop: 14 }}>
            <button type="button" className="btn" onClick={() => setNonce(n => n + 1)}>Retry</button>
          </div>
        </div>
      </>
    );
  }

  if (!an) {
    return (
      <>
        {bar}
        <div className="card">
          <div className="empty">
            {loading
              ? "Loading global market data…"
              : "No NIFTY 50 price history found in global_prices. The daily sync job populates it — try Refresh in a moment."}
          </div>
        </div>
      </>
    );
  }

  const stale = Date.now() - new Date(an.latestDate).getTime() > 7 * 86400e3;
  const meta = TICKER_META[selectedTicker] || { label: selectedTicker, region: "Other", tip: "" };
  const align = ALIGNS.find(a => a.key === alignKey)!;
  const chartSeries = an.seriesMap[selectedTicker]?.[alignKey] || [];
  const gaps = an.gapsByTicker[selectedTicker] || [];
  const gapPts = gapDays === 0 ? gaps : gaps.slice(-gapDays);
  const gapPtsForChart = gapPts.map(g => ({ date: g.date, gap: g.gap * 100, us: g.us * 100 }));
  const beta = an.betas[selectedTicker] || null;
  const gapCorr = an.gapCorrByTicker[selectedTicker] || null;
  const latest = reports[0];
  // Daily runs only cover the last few days, so historical flags live in
  // backfill runs — show the most recent run that actually recorded flags.
  const flaggedRun = reports.find(r => (r.flags || []).length > 0) || null;
  const shownFlags = flaggedRun
    ? [...flaggedRun.flags]
        .sort((a, b) => String(b.date || "").localeCompare(String(a.date || "")))
        .slice(0, 25)
    : [];

  const corrCard = () => {
    const c = an.corr[selectedTicker];
    return (
      <div className="card stat">
        <div className="stat-label">
          NIFTY 50 vs {meta.label}<Info side="left" text={meta.tip + " Correlation below is the latest value of the rolling correlation of daily log returns over the selected window; same-day and lagged alignments are both shown."} />
        </div>
        <div className="stat-value" style={{ color: c?.same != null && c.same >= 0 ? "var(--red)" : c?.same != null ? "var(--green)" : undefined }}>
          {num(c?.same)}
        </div>
        <div className="stat-foot">Same-day · lagged {num(c?.lag)} · {win}-day rolling<Info text="The lagged value compares each India trading day with the most recent completed session of the other market strictly before it (overnight information). Market holidays leave gaps — nothing is fabricated." /></div>
      </div>
    );
  };

  return (
    <>
      {bar}

      {loading && <div className="alert alert-warn"><span>Refreshing global market data…</span></div>}
      {stale && (
        <div className="alert alert-warn">
          <span>
            Latest data is <b>{an.latestDate}</b> — older than 7 days. The daily sync job may not have run recently; figures below are stale.<Info side="left" text="Global market prices are refreshed by a scheduled job on weekdays. If the newest date is old, treat correlations and gaps as of that date, not today." />
          </span>
        </div>
      )}

      <div className="stats">
        {corrCard()}
        <div className="card stat">
          <div className="stat-label">Beta — NIFTY 50 vs lagged {meta.label}<Info text={`Sensitivity of NIFTY 50 daily returns to the previous session's ${meta.label} return, from a regression of India returns on lagged returns. Beta 0.5 means India has historically moved 0.5% for each 1% move in the prior session. R² shows how much of India's movement the prior session explains.`} /></div>
          <div className="stat-value">{beta ? num(beta.beta) : "—"}</div>
          <div className="stat-foot">
            {beta
              ? <>R² {num(beta.r2)} · {beta.n} obs<Info text="Number of India trading days with both an India return and a prior session return." /></>
              : "Not enough overlapping history"}
          </div>
        </div>
      </div>

      <div className="two">
        <div className="card">
          <div className="card-title">
            <h3>
              Rolling correlation<Info side="left" text="Correlation of daily log returns measured over a rolling window of the most recent observations, so you can see whether the link between two markets is strengthening or weakening over time. Points before the window is full are blank." />
            </h3>
            <span className="gm-controls">
              <span className="seg" role="group" aria-label="Alignment">
                {ALIGNS.map(a => (
                  <button key={a.key} type="button" className={alignKey === a.key ? "active" : ""} onClick={() => setAlignKey(a.key as "same" | "lag")} title={a.tip}>{a.label}</button>
                ))}
              </span>
            </span>
          </div>
          <div className="gm-chart">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartSeries} margin={{ top: 8, right: 10, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="0" stroke={chart.grid} vertical={false} />
                <XAxis dataKey="date" tick={{ fill: chart.axis, fontSize: 11 }} tickFormatter={(d: any) => String(d).slice(2, 7)} minTickGap={56} tickMargin={8} axisLine={{ stroke: chart.axisLine }} tickLine={false} />
                <YAxis domain={[-1, 1]} tick={{ fill: chart.axis, fontSize: 11 }} axisLine={false} tickLine={false} tickFormatter={(v: number) => v.toFixed(1)} width={30} />
                <ReferenceLine y={0} stroke={chart.ref} />
                <Tooltip content={<CorrTip chart={chart} />} cursor={{ stroke: chart.axisLine, strokeWidth: 1 }} />
                <Line type="monotone" dataKey="v" stroke={chart.accent} strokeWidth={1.8} dot={false} connectNulls={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <div className="legend">
            <span><i style={{ background: chart.accent }} />{meta.label} vs NIFTY 50 · {win}-day rolling · {align.label} alignment</span>
          </div>
          <p className="note">
            Pearson correlation of daily log returns.{alignKey === "lag"
              ? " Lagged: India day t is paired with the latest completed " + meta.label + " session strictly before it — the overnight move available before India opens. Holidays leave gaps."
              : " Same-day: both markets' returns recorded on the same calendar date."}
            Blank stretches mean the window was not yet full.
          </p>
        </div>

        <div className="card">
          <div className="card-title">
            <h3>
              Gap analysis<Info side="left" text={`Does India open along the lines of the previous session's ${meta.label}? Each point is one India trading day: the horizontal axis is the ${meta.label} return of the session before India opened; the vertical axis is NIFTY 50's opening gap — today's open versus yesterday's close, in %.`} />
            </h3>
            <span className="gm-controls">
              <span className="seg" role="group" aria-label="Period">
                {GAP_PERIODS.map(g => (
                  <button key={g.label} type="button" className={gapDays === g.days ? "active" : ""} onClick={() => setGapDays(g.days)}>{g.label}</button>
                ))}
              </span>
            </span>
          </div>
          {gapPtsForChart.length === 0 ? (
            <div className="empty">No gap data yet.</div>
          ) : (
            <>
              <div className="gm-chart">
                <ResponsiveContainer width="100%" height="100%">
                  <ScatterChart margin={{ top: 8, right: 10, left: 0, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="0" stroke={chart.grid} />
                    <XAxis type="number" dataKey="us" tick={{ fill: chart.axis, fontSize: 11 }} tickFormatter={(v: number) => v.toFixed(1) + "%"} tickMargin={6} axisLine={{ stroke: chart.axisLine }} tickLine={false} domain={["auto", "auto"]} />
                    <YAxis type="number" dataKey="gap" tick={{ fill: chart.axis, fontSize: 11 }} tickFormatter={(v: number) => v.toFixed(1) + "%"} axisLine={false} tickLine={false} width={44} domain={["auto", "auto"]} />
                    <ZAxis range={[26, 26]} />
                    <ReferenceLine x={0} stroke={chart.ref} />
                    <ReferenceLine y={0} stroke={chart.ref} />
                    <Tooltip content={<GapTip chart={chart} />} cursor={{ strokeDasharray: "3 3", stroke: chart.ref }} />
                    <Scatter data={gapPtsForChart} fill={chart.accent} fillOpacity={0.5} />
                  </ScatterChart>
                </ResponsiveContainer>
              </div>
              <div className="legend">
                <span><i style={{ background: chart.accent, borderRadius: "50%" }} />India trading days ({gapPtsForChart.length})</span>
                <span>Correlation of gap vs prior {meta.label} move: <b>{num(gapCorr)}</b><Info text={`Pearson correlation between NIFTY 50 opening gaps and the prior session's ${meta.label} return. Near 0 means the prior session barely predicts how India opens.`} /></span>
              </div>
              <p className="note">
                X: {meta.label} return of the prior session. Y: NIFTY 50 opening gap (open vs previous close).
                Days without a prior session are excluded.
              </p>
            </>
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <h3>
            Data quality<Info side="left" text="A health check written by the global-markets sync on every run: how many price rows were upserted, which tickers failed to fetch, and which daily moves were flagged for manual review. Public data — the same for every account." />
          </h3>
          <span>{latest ? `last run ${fmtTime(latest.run_at)}` : "no runs recorded"}</span>
        </div>

        {!latest ? (
          <div className="empty">No quality reports yet.</div>
        ) : (
          <>
            <div className="coverage-line">
              <span className={"tag " + (latest.ok ? "tag-buy" : "tag-ca")}>{latest.ok ? "healthy" : "issues"}</span>
              <span>Job <b>{latest.job}</b></span>
              <span className="dot-sep">·</span>
              <span><b>{latest.rows_upserted.toLocaleString("en-IN")}</b> rows upserted<Info text="Price rows written or updated by this run. An idempotent upsert means re-running never duplicates rows." /></span>
              <span className="dot-sep">·</span>
              <span>
                Failed tickers:{" "}
                {latest.failed_tickers && latest.failed_tickers.length
                  ? <b>{latest.failed_tickers.join(", ")}</b>
                  : "none"}
                <Info text="Tickers whose fetch failed after retries in this run. Their prices are simply not updated — nothing is fabricated to cover the gap." />
              </span>
            </div>

            {flaggedRun ? (
              <>
                <div className="stat-label" style={{ marginTop: 16, marginBottom: 6 }}>
                  Flagged for review — {flaggedRun.job} run, {fmtTime(flaggedRun.run_at)} · showing {shownFlags.length} of {flaggedRun.flags.length}
                  <Info text="Moves or missing-day streaks that exceeded a per-ticker threshold, set aside for a human look. Daily runs only cover the last few days, so older flags come from backfill runs." />
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Date</th>
                        <th>Ticker</th>
                        <th>Flag<Info side="left" text="A flag marks a data point worth a human look — it is not necessarily an error." /></th>
                        <th className="right">Detail</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shownFlags.map((f: any, i: number) => (
                      <tr key={i}>
                        <td>{f.date || "—"}</td>
                        <td><span className="asset-ticker">{f.ticker}</span></td>
                        <td>
                          <span className="tag tag-ca" style={{ textTransform: "none" }}>
                            {f.kind === "big_move" ? "big move" : f.kind === "long_gap" ? "long gap" : f.kind}
                            <Info text={f.kind === "big_move"
                              ? "Daily move larger than this ticker's threshold (indices 6%, VIX 30%, FX 3% …). Large moves are often real — the flag asks for a sanity check, not a correction."
                              : "More than the allowed number of weekdays missing between two sessions for this ticker — may indicate a source problem rather than a holiday."} />
                          </span>
                        </td>
                        <td className="right">
                          {f.kind === "big_move"
                            ? <>{pctSigned((f.pct ?? 0) / 100)} &gt; {f.threshold}% threshold</>
                            : <>{f.missing_days} missing days before {f.date}</>}
                        </td>
                      </tr>
                    ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <p className="note" style={{ marginTop: 16 }}>No flags in the last {reports.length} runs.</p>
            )}

            <div className="table-wrap" style={{ marginTop: 14 }}>
              <table>
                <thead>
                  <tr>
                    <th>Run<Info side="left" text="When the sync job ran (IST-local formatting)." /></th>
                    <th>Job</th>
                    <th>Status</th>
                    <th className="right">Rows upserted</th>
                    <th>Failed tickers</th>
                  </tr>
                </thead>
                <tbody>
                  {reports.map(r => (
                    <tr key={r.id}>
                      <td>{fmtTime(r.run_at)}</td>
                      <td><span className="asset-ticker">{r.job}</span></td>
                      <td><span className={"tag " + (r.ok ? "tag-buy" : "tag-ca")}>{r.ok ? "ok" : "issues"}</span></td>
                      <td className="right">{r.rows_upserted.toLocaleString("en-IN")}</td>
                      <td style={{ color: r.failed_tickers?.length ? "var(--amber)" : "var(--muted-2)" }}>
                        {r.failed_tickers?.length ? r.failed_tickers.join(", ") : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
                  </table>
            </div>
            <p className="note">
              Thresholds are per-ticker (e.g. 6% for equity indices, 30% for VIX, 3% for USD/INR) so a volatile
              ticker is not flagged weekly. GIFT Nifty is a configured placeholder — it is not available on
              yfinance, so no rows are invented for it.
            </p>
          </>
        )}
      </div>
    </>
  );
}