"use client";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { ComposedChart, Area, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceLine, ReferenceDot } from "recharts";
import { supabase } from "../lib/supabase";

const API_URL = (process.env.NEXT_PUBLIC_RISK_API_URL || "http://localhost:8000").replace(/\/$/, "");

const inr = (n: number | null | undefined) => n == null ? "—" : "₹" + Math.round(n).toLocaleString("en-IN");
const inrSigned = (n: number | null | undefined) =>
  n == null ? "—" : (n >= 0 ? "+" : "-") + "₹" + Math.round(Math.abs(n)).toLocaleString("en-IN");
const pct = (n: number | null | undefined, d = 2) => n == null ? "—" : (n * 100).toFixed(d) + "%";
const pctSigned = (n: number | null | undefined, d = 2) =>
  n == null ? "—" : (n >= 0 ? "+" : "") + (n * 100).toFixed(d) + "%";
const num = (n: number | null | undefined, d = 2) => n == null ? "—" : n.toFixed(d);

const LOOKBACKS: { label: string; days: number }[] = [
  { label: "1Y", days: 252 },
  { label: "2Y", days: 504 },
  { label: "3Y", days: 756 },
];

function Info({ text, side }: { text: string; side?: "left" | "right" }) {
  return (
    <span className={"info" + (side === "left" ? " info-left" : side === "right" ? " info-right" : "")} tabIndex={0} role="note" aria-label={text} data-tip={text}>i</span>
  );
}

function corrColor(v: number | null, dark: boolean): string {
  if (v == null) return "var(--surface-2)";
  const a = Math.min(0.72, 0.10 + Math.abs(v) * 0.62);
  if (v >= 0) return dark ? `rgba(248,113,113,${a})` : `rgba(220,38,38,${a})`;
  return dark ? `rgba(45,212,191,${a})` : `rgba(13,148,136,${a})`;
}

function shortTicker(t: string) {
  return t.length > 11 ? t.slice(0, 10) + "…" : t;
}

function fmtTime(iso: string | null | undefined) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return d.toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  } catch { return ""; }
}

export default function RiskPanel({ portfolioId, dark }: { portfolioId: string | null; dark: boolean }) {
  const [lookback, setLookback] = useState(252);
  const [nonce, setNonce] = useState(0);
  const [data, setData] = useState<any | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [hoverCell, setHoverCell] = useState<{ i: number; j: number } | null>(null);
  const forceRef = useRef(false);
  const reqId = useRef(0);

  useEffect(() => {
    if (!portfolioId) return;
    const id = ++reqId.current;
    let cancelled = false;
    (async () => {
      setLoading(true);
      setError(null);
      try {
        const { data: { session } } = await supabase.auth.getSession();
        if (!session) { if (!cancelled) setError({ status: 401, message: "Session expired — sign in again." }); return; }
        const res = await fetch(`${API_URL}/risk`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${session.access_token}` },
          body: JSON.stringify({ portfolio_id: portfolioId, lookback_days: lookback, force: forceRef.current }),
        });
        forceRef.current = false;
        let body: any = null;
        try { body = await res.json(); } catch { /* non-JSON error */ }
        if (cancelled || id !== reqId.current) return;
        if (!res.ok) {
          const detail = body?.detail;
          const message = typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : `Request failed (${res.status}).`;
          setData(null);
          setError({ status: res.status, message });
          return;
        }
        setHoverCell(null);
        setData(body);
      } catch {
        if (!cancelled && id === reqId.current) {
          setData(null);
          setError({ status: 0, message: "Could not reach the risk service. Check your connection — the analytics API may be starting up or unreachable." });
        }
      } finally {
        if (!cancelled && id === reqId.current) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [portfolioId, lookback, nonce]);

  function recompute() { forceRef.current = true; setNonce(n => n + 1); }
  function changeLookback(days: number) {
    if (days === lookback) return;
    setData(null);
    setLookback(days);
  }

  const chart = useMemo(() => dark ? {
    tip: { background: "#111111", border: "1px solid #2a2a2a", borderRadius: 8, color: "#f5f5f5", fontSize: 12, boxShadow: "0 10px 28px rgba(0,0,0,.7)" },
    grid: "#181818", axis: "#8f8f8f", axisLine: "#262626", ref: "#3f3f3f",
    portfolio: "#fafafa", benchmark: "#a3a3a3", trough: "#f87171",
    areaFrom: "rgba(250,250,250,0.22)", areaTo: "rgba(250,250,250,0)",
    surface: "#0a0a0a",
  } : {
    tip: { background: "#ffffff", border: "1px solid #e5e7eb", borderRadius: 8, color: "#111827", fontSize: 12, boxShadow: "0 10px 26px rgba(0,0,0,.10)" },
    grid: "#eef0f3", axis: "#6b7280", axisLine: "#e5e7eb", ref: "#d1d5db",
    portfolio: "#111827", benchmark: "#9ca3af", trough: "#b91c1c",
    areaFrom: "rgba(17,24,39,0.16)", areaTo: "rgba(17,24,39,0)",
    surface: "#ffffff",
  }, [dark]);

  const bar = (
    <div className="risk-bar">
      <div className="risk-bar-info">
        {data ? (
          <>
            <span>Window <b>{data.window?.start}</b> → <b>{data.window?.end}</b></span>
            <span className="dot-sep">·</span>
            <span>{data.window?.n_days} daily returns</span>
            <span className="dot-sep">·</span>
            <span>Benchmark {data.window?.benchmark}</span>
            {data.cached && <span className="tag tag-neutral" style={{ marginLeft: 8 }} title={`Cached result from ${fmtTime(data.computed_at)}`}>cached</span>}
          </>
        ) : (
          <span>{error ? "Risk analytics" : "Loading risk analytics…"}</span>
        )}
      </div>
      <div className="risk-controls">
        <div className="seg" role="group" aria-label="Lookback window">
          {LOOKBACKS.map(l => (
            <button key={l.days} type="button" className={lookback === l.days ? "active" : ""} onClick={() => changeLookback(l.days)} title={`Use the last ${l.days} trading days (~${l.label})`}>{l.label}</button>
          ))}
        </div>
        <button type="button" className="btn-ghost" onClick={recompute} disabled={loading}>{loading ? "Computing…" : "Recompute"}</button>
      </div>
    </div>
  );

  if (!portfolioId) {
    return <div className="card"><div className="empty">Loading portfolio…</div></div>;
  }

  if (error) {
    const isSchema = error.status === 409;
    const is422 = error.status === 422;
    const title = isSchema ? "Risk database setup pending"
      : is422 ? "Not enough data for risk analytics yet"
      : error.status === 401 ? "Session expired"
      : "Risk service unavailable";
    return (
      <>
        {bar}
        <div className="card risk-error">
          <div className="risk-error-head">{title}</div>
          <p className="risk-error-msg">{error.message}</p>
          {isSchema && (
            <ol className="risk-steps">
              <li>Open your Supabase project → <b>SQL Editor</b> and run <code className="inline-code">supabase/schema_phase2.sql</code> from the repository.</li>
              <li>Backfill price history once: <code className="inline-code">python -m mini_aladdin.backfill_history</code></li>
              <li>Come back and press <b>Recompute</b>.</li>
            </ol>
          )}
          {is422 && (
            <p className="risk-error-hint">
              Risk metrics need at least ~60–252 days of overlapping price history for your holdings and the NIFTY 50 benchmark.
              Run <code className="inline-code">python -m mini_aladdin.backfill_history</code> to load history, then recompute.
            </p>
          )}
          <div style={{ marginTop: 14 }}>
            <button type="button" className="btn" onClick={() => { forceRef.current = true; setNonce(n => n + 1); }}>Retry</button>
          </div>
        </div>
      </>
    );
  }

  if (!data) {
    return (
      <>
        {bar}
        <div className="card"><div className="empty">Computing volatility, beta, VaR, correlations and stress tests…</div></div>
      </>
    );
  }

  const m = data.metrics;
  const v = data.var;
  const corr = data.correlation;
  const excluded: string[] = data.coverage?.excluded || [];
  const warnings: string[] = data.warnings || [];
  const stress: any[] = data.stress || [];

  const corrTickers: string[] = corr?.tickers || [];
  const corrMatrix: (number | null)[][] = corr?.matrix || [];
  const corrOverlap: number[][] = corr?.overlap_days || [];
  const corrAvg = useMemo(() => {
    const vals: number[] = [];
    for (let i = 0; i < corrTickers.length; i++) {
      for (let j = i + 1; j < corrTickers.length; j++) {
        const x = corrMatrix[i]?.[j];
        if (typeof x === "number") vals.push(x);
      }
    }
    return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
  }, [corrTickers, corrMatrix]);

  return (
    <>
      {bar}

      {loading && <div className="alert alert-warn"><span>Recomputing with the selected lookback…</span></div>}
      {excluded.length > 0 && (
        <div className="alert alert-warn">
          <span>
            Insufficient price history (needs at least 60 trading days) for <b>{excluded.join(", ")}</b>. These holdings are excluded from statistical metrics and use assumed betas in stress tests — see notes below.
          </span>
        </div>
      )}

      {m ? (
        <div className="stats">
          <div className="card stat">
            <div className="stat-label">Volatility<Info side="left" text="Annualized volatility: how much the portfolio's daily returns swing around their average, scaled to a year (× √252). Higher means a bumpier ride. Computed from adjusted closing prices over the lookback window." /></div>
            <div className="stat-value">{pct(m.annualized_volatility)}</div>
            <div className="stat-foot">Daily {pct(m.daily_volatility)} · annualized</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Beta vs Nifty 50<Info text="Sensitivity of the portfolio to moves in the Nifty 50 index, from a regression of daily portfolio returns on Nifty returns. Beta 1.2 means the portfolio has historically moved 1.2% for each 1% Nifty move. R² shows how much of the portfolio's movement is explained by the index." /></div>
            <div className="stat-value">{m.beta == null ? "—" : num(m.beta)}</div>
            <div className="stat-foot">{m.beta == null ? "Benchmark history missing" : `R² ${num(m.beta_r2)} · ${m.beta_obs} obs`}</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Sharpe ratio<Info text="Return earned per unit of total risk: (annualized return − risk-free rate) ÷ annualized volatility. Higher is better. The risk-free rate is the return you could earn with no risk (India 10Y G-sec / setting in app_settings)." /></div>
            <div className={"stat-value " + ((m.sharpe ?? 0) >= 0 ? "pos" : "neg")}>{m.sharpe == null ? "—" : num(m.sharpe)}</div>
            <div className="stat-foot">Return {pct(m.annualized_return)} vs rf {pct(m.risk_free_rate)}</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Sortino ratio<Info text="Like the Sharpe ratio, but only penalises downside volatility — the size and frequency of losses below the risk-free rate. Upward swings don't count against you, which matches how most investors feel about risk." /></div>
            <div className={"stat-value " + ((m.sortino ?? 0) >= 0 ? "pos" : "neg")}>{m.sortino == null ? "—" : num(m.sortino)}</div>
            <div className="stat-foot">Downside deviation {pct(m.downside_deviation)}</div>
          </div>
        </div>
      ) : (
        <div className="alert alert-warn">
          <span>Not enough overlapping return history to compute statistical metrics (volatility, beta, Sharpe, Sortino, VaR) for this portfolio. Coverage: {pct(data.coverage?.covered_weight)} of portfolio value. Correlation and stress tests below use whatever data is available.</span>
        </div>
      )}

      <div className="two risk-two">
        <div className="card">
          <div className="card-title">
            <h3>Value at Risk<Info side="left" text="Value at Risk (VaR) estimates the loss you would expect to exceed only rarely: at 95% confidence, roughly 1 trading day in 20 should lose more than this number. Shown as a positive loss amount in ₹ and as a % of portfolio value." /></h3>
            <span>{m ? `${pct(data.coverage?.covered_weight, 1)} of value covered` : "Metrics unavailable"}</span>
          </div>
          {!v ? <div className="empty">VaR needs enough return history for your holdings.</div> : (
            <>
              <div className="var-top">
                {(["historical", "parametric"] as const).map(method => {
                  const cell = v[method]?.["1"]?.["95"];
                  const c99 = v[method]?.["1"]?.["99"];
                  return (
                    <div className={"var-block var-block-" + method} key={method}>
                      <div className="var-label">
                        <span className={"vb-dot " + (method === "historical" ? "vb-hist" : "vb-param")} />
                        {method === "historical" ? "Historical VaR" : "Parametric VaR"}
                        <Info text={method === "historical"
                          ? "Historical (empirical) VaR: take the portfolio's actual daily returns over the lookback window and read off the loss at the chosen percentile. No distribution assumption, so fat tails and crashes are captured directly."
                          : "Parametric (variance-covariance) VaR: assumes returns are normally distributed. Loss = z-score × portfolio volatility × √days, where portfolio volatility comes from the covariance matrix of holdings. Underestimates extreme moves when returns have fat tails."} />
                      </div>
                      <div className="var-value">{cell ? inr(cell.loss_amount) : "—"}</div>
                      <div className="var-sub">1-day 95% · {cell ? pct(cell.loss_pct) : "—"}</div>
                      <div className="var-sub" style={{ marginTop: 2 }}>1-day 99% · {c99 ? `${inr(c99.loss_amount)} (${pct(c99.loss_pct)})` : "—"}</div>
                    </div>
                  );
                })}
              </div>

              <VarBars varData={v} />

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Horizon<Info side="left" text="How many trading days the loss is measured over. 1-day VaR is the daily loss threshold; 10-day VaR shows the cumulative loss over roughly two weeks. Historical 10-day values are computed from overlapping 10-day returns where enough history exists (otherwise scaled by √10)." /></th>
                      <th className="right">Confidence<Info text="Probability that the loss will not exceed the VaR. 99% means only about 1 trading day in 100 is expected to be worse — a larger, rarer loss than the 95% figure." /></th>
                      <th className="right">Historical ₹<Info text="Empirical VaR loss amount in rupees: loss % × current portfolio value." /></th>
                      <th className="right">Historical %</th>
                      <th className="right">Parametric ₹<Info text="Normal-distribution VaR loss amount in rupees: z-score × daily portfolio sigma × √days × portfolio value, using the covariance matrix of holdings." /></th>
                      <th className="right">Parametric %</th>
                    </tr>
                  </thead>
                  <tbody>
                    {([["1", "1 day"], ["10", "10 days"]] as const).flatMap(([h, hLabel]) =>
                      (["95", "99"] as const).map(c => {
                        const hc = v.historical?.[h]?.[c];
                        const pc = v.parametric?.[h]?.[c];
                        return (
                          <tr key={h + c}>
                            <td>{hLabel}</td>
                            <td className="right">{c}%</td>
                            <td className="right neg">{hc ? inr(hc.loss_amount) : "—"}</td>
                            <td className="right neg">{hc ? pct(hc.loss_pct) : "—"}</td>
                            <td className="right neg">{pc ? inr(pc.loss_amount) : "—"}</td>
                            <td className="right neg">{pc ? pct(pc.loss_pct) : "—"}</td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
              <p className="note">
                Losses shown as positive numbers. Historical uses empirical return quantiles (direct 10-day windows). Parametric: z × σ × √h with daily σ {v.parametric_notes?.daily_volatility != null ? pct(v.parametric_notes.daily_volatility) : "—"}.
                {v.parametric_notes?.error ? " Parametric VaR unavailable: insufficient covariance observations." : ""}
              </p>
            </>
          )}
        </div>

        <div className="card risk-heat-card">
          <div className="card-title">
            <h3>Correlation matrix<Info text="Correlation measures how two holdings move together, from -1 (opposite directions) to +1 (in lockstep). Lower or negative correlations mean more diversification — one holding's losses are more likely to be offset by another's gains. Computed from pairwise overlapping daily returns; blank cells mean too little overlapping history." /></h3>
            <span>{corrTickers.length} asset{corrTickers.length === 1 ? "" : "s"}{corrAvg != null ? ` · avg ${corrAvg.toFixed(2)}` : ""}</span>
          </div>
          {corrTickers.length === 0 ? <div className="empty">No correlation data yet.</div> : (
            <>
              <div className="heatmap-scroll">
                <div className="heatmap" style={{ gridTemplateColumns: `minmax(78px, auto) repeat(${corrTickers.length}, minmax(46px, 1fr))` }}>
                  <div />
                  {corrTickers.map((t: string) => (
                    <div key={"col-" + t} className="hm-col" title={t}>{shortTicker(t)}</div>
                  ))}
                  {corrTickers.map((rowT: string, i: number) => (
                    <Fragment key={"row-" + rowT}>
                      <div className="hm-row" title={rowT}>{shortTicker(rowT)}</div>
                      {corrTickers.map((colT: string, j: number) => {
                        const val = corrMatrix[i]?.[j];
                        const n = corrOverlap[i]?.[j];
                        const isHover = hoverCell?.i === i && hoverCell?.j === j;
                        const dim = hoverCell != null && !isHover && hoverCell.i !== i && hoverCell.j !== j && hoverCell.i !== j && hoverCell.j !== i;
                        const lightText = dark && val != null && Math.abs(val) >= 0.45;
                        return (
                          <div
                            key={rowT + "-" + colT}
                            className={"hm-cell" + (i === j ? " hm-diag" : "") + (isHover ? " hm-active" : "") + (dim ? " hm-dim" : "")}
                            style={{ background: corrColor(val, dark), color: lightText ? "#ffffff" : undefined }}
                            title={`${rowT} vs ${colT}: ${val == null ? "insufficient overlapping history" : val.toFixed(2)}${n ? ` (${n} common days)` : ""}`}
                            tabIndex={0}
                            role="img"
                            aria-label={`${rowT} vs ${colT}: ${val == null ? "insufficient history" : val.toFixed(2)}`}
                            onMouseEnter={() => setHoverCell({ i, j })}
                            onMouseLeave={() => setHoverCell(null)}
                            onFocus={() => setHoverCell({ i, j })}
                            onBlur={() => setHoverCell(null)}
                          >
                            {val == null ? "—" : val.toFixed(2)}
                          </div>
                        );
                      })}
                    </Fragment>
                  ))}
                </div>
              </div>
              <div className="hm-footer">
                <div className="hm-scale">
                  <span>-1</span>
                  <i className="hm-bar" />
                  <span>0</span>
                  <i className="hm-bar hm-bar-pos" />
                  <span>+1</span>
                </div>
                <div className="hm-readout">
                  {hoverCell ? (
                    <>
                      <b>{corrTickers[hoverCell.i]}</b> vs <b>{corrTickers[hoverCell.j]}</b> ·{" "}
                      {corrMatrix[hoverCell.i]?.[hoverCell.j] == null
                        ? "insufficient overlapping history"
                        : <>correlation <b>{corrMatrix[hoverCell.i][hoverCell.j]!.toFixed(2)}</b> over {corrOverlap[hoverCell.i]?.[hoverCell.j] ?? "—"} common days</>}
                    </>
                  ) : (
                    <span>Hover or focus a cell for pair details</span>
                  )}
                </div>
              </div>
              <p className="note">
                Pairwise Pearson correlation of daily returns. Minimum {corr.min_pair_obs} common days required; teal = negative, red = positive.
              </p>
            </>
          )}
        </div>
      </div>

      <div className="card" style={{ marginBottom: 12 }}>
        <div className="card-title">
          <h3>Stress tests<Info side="left" text="Scenario analysis: what happens to today's portfolio under an extreme but plausible event. Unlike VaR (which is probabilistic), stress tests are deterministic 'what if' shocks applied to current holdings, so they can capture events that history alone doesn't show." /></h3>
          <span>{stress.length} scenario{stress.length === 1 ? "" : "s"}</span>
        </div>
        {stress.length === 0 ? <div className="empty">No stress scenarios configured.</div> : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Scenario</th>
                  <th>What it does</th>
                  <th className="right">Impact (₹)<Info side="right" text="Estimated change in the current portfolio's market value under the scenario. Negative means a loss." /></th>
                  <th className="right">Impact (%)<Info text="Impact as a percentage of current portfolio value." /></th>
                </tr>
              </thead>
              <tbody>
                {stress.map((sc: any) => (
                  <tr key={sc.id}>
                    <td style={{ color: "var(--text)", fontWeight: 500, whiteSpace: "nowrap" }}>{sc.name}</td>
                    <td style={{ color: "var(--muted)", fontSize: 12.5, minWidth: 220 }}>{sc.description || sc.error || ""}</td>
                    {sc.error ? (
                      <td colSpan={2} className="right" style={{ color: "var(--amber)", fontSize: 12.5, whiteSpace: "normal" }}>{sc.error}</td>
                    ) : (
                      <>
                        <td className={"right " + ((sc.total_impact ?? 0) >= 0 ? "pos" : "neg")} style={{ fontWeight: 600 }}>{inrSigned(sc.total_impact)}</td>
                        <td className={"right " + ((sc.total_impact_pct ?? 0) >= 0 ? "pos" : "neg")}>{pctSigned(sc.total_impact_pct)}</td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {stress.map((sc: any) => {
        if (sc.error) return null;
        if (sc.type === "market_shock") return <MarketShockCard key={sc.id} sc={sc} />;
        if (sc.type === "historical_replay") return <ReplayCard key={sc.id} sc={sc} chart={chart} />;
        if (sc.type === "rate_shock") return <RateShockCard key={sc.id} sc={sc} />;
        return null;
      })}

      <div className="card">
        <div className="card-title">
          <h3>Data coverage &amp; notes</h3>
          <span>{data.engine_version ? `engine v${data.engine_version}` : ""}{data.computed_at ? ` · computed ${fmtTime(data.computed_at)}` : ""}</span>
        </div>
        <div className="coverage-line">
          <span><b>{data.coverage?.n_covered}</b> of <b>{data.coverage?.n_positions}</b> positions included in statistical metrics</span>
          <span className="dot-sep">·</span>
          <span><b>{pct(data.coverage?.covered_weight, 1)}</b> of portfolio value covered</span>
          <span className="dot-sep">·</span>
          <span>Window <b>{data.window?.start}</b> → <b>{data.window?.end}</b> ({data.window?.n_days} returns, {data.window?.lookback_days}-day lookback)</span>
        </div>

        <div className="table-wrap" style={{ marginTop: 12 }}>
          <table>
            <thead>
              <tr>
                <th>Holding</th>
                <th className="right">Weight<Info text="Share of total portfolio market value." /></th>
                <th className="right">Beta<Info text="Estimated sensitivity to the Nifty 50 from daily returns over the lookback window. 'Assumed' means there wasn't enough history, so a default (1.0 for equities, 0.0 for debt) was used." /></th>
                <th className="right">R²<Info text="Goodness of fit of the beta regression: the fraction of the holding's daily moves explained by Nifty 50 moves. Closer to 1 means the index is a strong explanation." /></th>
                <th>Source</th>
                <th className="right">In metrics</th>
              </tr>
            </thead>
            <tbody>
              {(data.positions || []).map((p: any) => (
                <tr key={p.ticker}>
                  <td><span className="asset-ticker">{p.ticker}</span></td>
                  <td className="right">{pct(p.weight, 1)}</td>
                  <td className="right">{num(p.beta)}</td>
                  <td className="right">{num(p.beta_r2)}</td>
                  <td>
                    <span className="tag tag-neutral" style={{ textTransform: "none" }}>
                      {p.beta_source === "estimated" ? "estimated" : "assumed"}
                    </span>
                  </td>
                  <td className="right">{p.included_in_metrics ? "Yes" : <span style={{ color: "var(--amber)" }}>No</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {warnings.length > 0 && (
          <div className="notes-list">
            <div className="stat-label" style={{ marginBottom: 6 }}>Notes &amp; warnings</div>
            <ul>
              {warnings.map((w: string, i: number) => <li key={i}>{w}</li>)}
            </ul>
          </div>
        )}
        <p className="note" style={{ marginTop: 12 }}>
          Method: simple daily returns from adjusted closes on the NIFTY 50 trading calendar; gaps of up to 3 trading days are forward-filled and longer gaps are never fabricated. Annualization uses 252 trading days; risk-free rate {m ? pct(m.risk_free_rate) : "—"}. Historical prices are sourced from yfinance (NSE), AMFI/mfapi.in (mutual funds) and FRED (India 10Y yield).
        </p>
      </div>
    </>
  );
}

/* ---------------- VaR comparison bars ---------------- */
function VarBars({ varData }: { varData: any }) {
  const rows: [string, string, string][] = [
    ["1", "95", "1-day 95%"],
    ["1", "99", "1-day 99%"],
    ["10", "95", "10-day 95%"],
    ["10", "99", "10-day 99%"],
  ];
  const items = rows.map(([h, c, label]) => ({
    label,
    hist: varData.historical?.[h]?.[c]?.loss_pct ?? null,
    param: varData.parametric?.[h]?.[c]?.loss_pct ?? null,
  }));
  const max = Math.max(0.0001, ...items.flatMap(it => [it.hist ?? 0, it.param ?? 0]));
  const width = (x: number | null) => x == null ? 0 : Math.max(3, Math.min(100, (x / max) * 100));
  return (
    <div className="varbars">
      <div className="varbars-head">
        <span className="varbars-title">Loss size comparison (% of portfolio)</span>
        <span className="varbars-legend">
          <i className="vb-dot vb-hist" />Historical
          <i className="vb-dot vb-param" />Parametric
        </span>
      </div>
      {items.map(it => (
        <div className="varbar-row" key={it.label}>
          <div className="varbar-label">{it.label}</div>
          <div className="varbar-tracks">
            <div className="varbar-track"><div className="varbar-fill vb-hist" style={{ width: `${width(it.hist)}%` }} /></div>
            <div className="varbar-track"><div className="varbar-fill vb-param" style={{ width: `${width(it.param)}%` }} /></div>
          </div>
          <div className="varbar-vals">
            <span>{it.hist == null ? "—" : (it.hist * 100).toFixed(2) + "%"}</span>
            <span>{it.param == null ? "—" : (it.param * 100).toFixed(2) + "%"}</span>
          </div>
        </div>
      ))}
    </div>
  );
}

/* ---------------- Stress scenario cards ---------------- */
function MarketShockCard({ sc }: { sc: any }) {
  const shock = sc.params?.shock_pct;
  return (
    <div className="card" style={{ marginBottom: 12 }}>
      <div className="card-title">
        <h3>{sc.name}<Info side="left" text="Instant market shock: each holding is repriced by beta × the assumed Nifty move. It answers 'if the index dropped 20% tomorrow, what would my portfolio be worth?' Betas are estimated from daily returns over the lookback window; holdings without enough history use an assumed beta." /></h3>
        <span>Portfolio {inrSigned(sc.total_impact)} · {pctSigned(sc.total_impact_pct)}</span>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Holding</th>
              <th className="right">Value</th>
              <th className="right">Beta</th>
              <th>Beta source</th>
              <th className="right">Shock impact %</th>
              <th className="right">Shock impact ₹</th>
            </tr>
          </thead>
          <tbody>
            {(sc.positions || []).map((p: any) => (
              <tr key={p.ticker}>
                <td><span className="asset-ticker">{p.ticker}</span></td>
                <td className="right">{inr(p.value)}</td>
                <td className="right">{num(p.beta)}</td>
                <td><span className="tag tag-neutral" style={{ textTransform: "none" }}>{p.beta_source}</span></td>
                <td className="right neg">{pctSigned(p.impact_pct)}</td>
                <td className="right neg">{inrSigned(p.impact_amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="note">
        {shock != null ? `Assumed Nifty move ${pctSigned(shock, 0)}. ` : ""}Impact % = beta × index shock; Impact ₹ = Impact % × current position value. Positions with an assumed beta are flagged in the notes.
      </p>
    </div>
  );
}

function RateShockCard({ sc }: { sc: any }) {
  const srcLabel: Record<string, string> = {
    duration: "modified duration",
    override: "manual rate beta",
    estimated: "estimated from 10Y yield",
    unavailable: "no data (0%)",
  };
  return (
    <div className="card" style={{ marginBottom: 12 }}>
      <div className="card-title">
        <h3>{sc.name}<Info side="left" text="Parallel upward shock of 100 basis points (1 percentage point) to interest rates. Bonds and debt holdings are repriced using modified duration: price change ≈ -duration × yield change. Equities and other assets are repriced by their estimated sensitivity to the India 10Y G-sec yield (monthly returns regressed on monthly yield changes), unless a manual rate beta is set." /></h3>
        <span>Portfolio {inrSigned(sc.total_impact)} · {pctSigned(sc.total_impact_pct)}</span>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Holding</th>
              <th className="right">Value</th>
              <th>Sensitivity source</th>
              <th className="right">Rate sensitivity</th>
              <th className="right">Impact %</th>
              <th className="right">Impact ₹</th>
            </tr>
          </thead>
          <tbody>
            {(sc.positions || []).map((p: any) => (
              <tr key={p.ticker}>
                <td><span className="asset-ticker">{p.ticker}</span></td>
                <td className="right">{inr(p.value)}</td>
                <td><span className="tag tag-neutral" style={{ textTransform: "none" }}>{srcLabel[p.source] || p.source}</span></td>
                <td className="right">
                  {p.source === "duration" && p.mod_duration != null ? `-${num(p.mod_duration)} × +${num((sc.params?.shock_bps || 0) / 100, 0)}pp`
                    : p.rate_beta != null ? `β ${num(p.rate_beta)} per +1pp`
                    : "—"}
                </td>
                <td className={"right " + ((p.impact_pct ?? 0) >= 0 ? "pos" : "neg")}>{pctSigned(p.impact_pct)}</td>
                <td className={"right " + ((p.impact_amount ?? 0) >= 0 ? "pos" : "neg")}>{inrSigned(p.impact_amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="note">
        Shock size: +{num((sc.params?.shock_bps ?? 100) / 100, 0)} percentage points on the {sc.params?.rate_index || "IN10Y"} yield.
        Modified duration<Info side="left" text="Modified duration measures how much a bond's price changes for a 1% change in yield. Duration 5 means roughly a 5% price fall if yields rise by 1 percentage point. Set it per security in the securities table." /> estimates price sensitivity directly; for equities, the engine regresses monthly returns on monthly changes in the India 10Y G-sec yield.
      </p>
    </div>
  );
}

function ReplayTooltip({ active, payload, label, chart }: any) {
  if (!active || !payload || payload.length === 0) return null;
  const port = payload.find((p: any) => p.dataKey === "portfolio");
  const bench = payload.find((p: any) => p.dataKey === "benchmark");
  const row = (color: string, name: string, val: any) => (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 16, padding: "1px 0" }}>
      <span style={{ display: "inline-flex", alignItems: "center", gap: 6, color: "var(--muted)" }}>
        <i style={{ width: 7, height: 7, borderRadius: 4, background: color, display: "inline-block" }} />{name}
      </span>
      <span style={{ fontVariantNumeric: "tabular-nums", fontWeight: 600, color: "var(--text)" }}>
        {Number(val).toFixed(1)}
        <span style={{ color: "var(--muted)", fontWeight: 400, marginLeft: 5 }}>({Number(val) - 100 >= 0 ? "+" : ""}{(Number(val) - 100).toFixed(1)}%)</span>
      </span>
    </div>
  );
  return (
    <div style={{ ...chart.tip, padding: "8px 11px", minWidth: 150 }}>
      <div style={{ color: "var(--muted)", fontSize: 11, marginBottom: 4 }}>{label}</div>
      {port && row(chart.portfolio, "Portfolio", port.value)}
      {bench && bench.value != null && row(chart.benchmark, "Nifty 50", bench.value)}
    </div>
  );
}

function ReplayCard({ sc, chart }: { sc: any; chart: any }) {
  const curve: any[] = sc.equity_curve || [];
  const bcurve: any[] = sc.benchmark_curve || [];
  const merged = curve.map((p: any, i: number) => ({
    date: p.date,
    portfolio: p.value,
    benchmark: bcurve[i]?.value ?? null,
  }));
  const gradId = "replayFill-" + (sc.id || "x").replace(/[^a-zA-Z0-9_-]/g, "");
  const trough = merged.length > 1 ? merged.reduce((a, b) => (b.portfolio < a.portfolio ? b : a)) : null;
  const yVals = merged.flatMap(p => [p.portfolio, p.benchmark]).filter((x): x is number => typeof x === "number" && Number.isFinite(x));
  const yMin = Math.floor(Math.min(...yVals, 100) * 0.99);
  const yMax = Math.ceil(Math.max(...yVals, 100) * 1.01);
  const srcLabel: Record<string, string> = { actual: "actual prices", beta: "beta estimate", mixed: "actual + beta gaps" };
  return (
    <div className="card" style={{ marginBottom: 12 }}>
      <div className="card-title">
        <h3>{sc.name}<Info side="left" text="Historical replay: applies the actual daily moves from the chosen crisis window to today's portfolio weights. Holdings with price history for that period use their real returns; those without use beta × Nifty's daily move as an estimate. Shows the path of ₹100 invested at the start of the window and the worst peak-to-trough fall (max drawdown)." /></h3>
        <span>{String(sc.params?.start || "").slice(0, 7)} to {String(sc.params?.end || "").slice(0, 7)}</span>
      </div>
      <div className="replay-stats">
        <div><div className="stat-label">Portfolio return</div><div className={"replay-val " + ((sc.total_impact_pct ?? 0) >= 0 ? "pos" : "neg")}>{pctSigned(sc.total_impact_pct)}</div></div>
        <div><div className="stat-label">On {inr(sc.params?.start_value)}<Info side="left" text="Estimated profit or loss in rupees if today's portfolio value had gone through this scenario." /></div><div className={"replay-val " + ((sc.total_impact ?? 0) >= 0 ? "pos" : "neg")}>{inrSigned(sc.total_impact)}</div></div>
        <div><div className="stat-label">Max drawdown<Info text="The largest peak-to-trough decline during the scenario: how far the portfolio fell from its highest point before recovering. Tells you the worst paper loss along the way." /></div><div className="replay-val neg">{pct(sc.max_drawdown)}</div></div>
        <div><div className="stat-label">Nifty 50 return<Info text="What the benchmark index itself did over the same window, for comparison." /></div><div className="replay-val">{pctSigned(sc.benchmark_return)}</div></div>
      </div>
      {merged.length > 1 && (
        <>
          <div className="replay-chart">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={merged} margin={{ top: 12, right: 14, left: 0, bottom: 0 }}>
                <defs>
                  <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={chart.areaFrom} />
                    <stop offset="100%" stopColor={chart.areaTo} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="0" stroke={chart.grid} vertical={false} />
                <XAxis dataKey="date" tick={{ fill: chart.axis, fontSize: 11 }} tickFormatter={(d: any) => String(d).slice(5)} minTickGap={46} tickMargin={8} axisLine={{ stroke: chart.axisLine }} tickLine={false} />
                <YAxis domain={[yMin, yMax]} tick={{ fill: chart.axis, fontSize: 11 }} axisLine={false} tickLine={false} tickFormatter={(v: number) => String(Math.round(v))} width={36} />
                <ReferenceLine y={100} stroke={chart.ref} strokeDasharray="3 3" />
                <Tooltip content={<ReplayTooltip chart={chart} />} cursor={{ stroke: chart.axisLine, strokeWidth: 1 }} />
                <Area type="monotone" dataKey="portfolio" stroke={chart.portfolio} strokeWidth={2.2} fill={`url(#${gradId})`} dot={false} activeDot={{ r: 4, stroke: chart.surface, strokeWidth: 2, fill: chart.portfolio }} name="portfolio" />
                <Line type="monotone" dataKey="benchmark" stroke={chart.benchmark} strokeWidth={1.6} strokeDasharray="5 3" dot={false} activeDot={{ r: 3, stroke: chart.surface, strokeWidth: 2, fill: chart.benchmark }} name="benchmark" />
                {trough && <ReferenceDot x={trough.date} y={trough.portfolio} r={3.5} fill={chart.trough} stroke={chart.surface} strokeWidth={2} />}
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <div className="legend">
            <span><i style={{ background: chart.portfolio }} />Portfolio (₹100 start)</span>
            <span><i style={{ background: chart.benchmark }} />Nifty 50 (₹100 start, dashed)</span>
            {trough && <span><i style={{ background: chart.trough, borderRadius: "50%" }} />Trough {inr(trough.portfolio)} on {trough.date}</span>}
          </div>
        </>
      )}
      <div className="table-wrap" style={{ marginTop: 12 }}>
        <table>
          <thead>
            <tr>
              <th>Holding</th>
              <th className="right">Weight<Info text="Share of current portfolio value." /></th>
              <th>Data used<Info text="'Actual prices' means the holding existed and had price history during the window. 'Beta estimate' uses beta × Nifty's daily move because there was no history for that period (e.g. a fund launched later). 'Actual + beta gaps' is a mix." /></th>
              <th className="right">Return in window</th>
              <th className="right">Impact ₹</th>
            </tr>
          </thead>
          <tbody>
            {(sc.positions || []).map((p: any) => (
              <tr key={p.ticker}>
                <td><span className="asset-ticker">{p.ticker}</span></td>
                <td className="right">{pct((p.value || 0) / (sc.params?.start_value || 1), 1)}</td>
                <td><span className="tag tag-neutral" style={{ textTransform: "none" }}>{srcLabel[p.data_source] || p.data_source}</span></td>
                <td className={"right " + ((p.total_return ?? 0) >= 0 ? "pos" : "neg")}>{pctSigned(p.total_return)}</td>
                <td className={"right " + ((p.impact_amount ?? 0) >= 0 ? "pos" : "neg")}>{inrSigned(p.impact_amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {(sc.warnings || []).length > 0 && (
        <p className="note" style={{ color: "var(--amber)" }}>{sc.warnings.join(" ")}</p>
      )}
    </div>
  );
}
