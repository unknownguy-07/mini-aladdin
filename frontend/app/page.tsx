"use client";
import { useEffect, useMemo, useState } from "react";
import { PieChart, Pie, Cell, Tooltip, ResponsiveContainer, BarChart, Bar, XAxis, YAxis, CartesianGrid } from "recharts";
import { supabase } from "../lib/supabase";
import { summarize, type Txn, type Security } from "../lib/analytics";

const COLORS = ["#f5c451", "#60a5fa", "#34d399", "#c084fc", "#fb7185", "#22d3ee", "#fb923c"];
const inr = (n: number | null | undefined) => n == null ? "—" : "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: 0 });
const pct = (n: number) => (n * 100).toFixed(1) + "%";
const initials = (t: string) => t.slice(0, 2).toUpperCase();

type Tab = "overview" | "holdings" | "transactions";

export default function Home() {
  const [session, setSession] = useState<any>(null);
  const [ready, setReady] = useState(false);
  const [email, setEmail] = useState(""); const [password, setPassword] = useState("");
  const [authMode, setAuthMode] = useState<"signin" | "signup">("signin");
  const [authMsg, setAuthMsg] = useState<string | null>(null);
  const [authBusy, setAuthBusy] = useState(false);
  const [portfolioId, setPortfolioId] = useState<string | null>(null);
  const [txns, setTxns] = useState<Txn[]>([]);
  const [prices, setPrices] = useState<Record<string, number>>({});
  const [secs, setSecs] = useState<Record<string, Security>>({});
  const [msg, setMsg] = useState<{ kind: "ok" | "err" | "warn"; text: string } | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [drag, setDrag] = useState(false);
  const [form, setForm] = useState({ trade_date: new Date().toISOString().slice(0, 10), ticker: "", txn_type: "BUY", quantity: "", price: "", fees: "", amount: "" });

  useEffect(() => {
    supabase.auth.getSession().then(({ data }) => { setSession(data.session); setReady(true); });
    const { data: sub } = supabase.auth.onAuthStateChange((_e, s) => setSession(s));
    return () => sub.subscription.unsubscribe();
  }, []);

  useEffect(() => { if (session) loadAll(); else { setPortfolioId(null); setTxns([]); } }, [session]);

  async function loadAll() {
    const uid = session.user.id;
    let { data: ports } = await supabase.from("portfolios").select("id").eq("user_id", uid).limit(1);
    let pid = ports?.[0]?.id;
    if (!pid) {
      const { data: created, error } = await supabase.from("portfolios").insert({ user_id: uid, name: "My Portfolio" }).select("id").single();
      if (error) { setMsg({ kind: "err", text: "Could not create portfolio: " + error.message }); return; }
      pid = created.id;
    }
    setPortfolioId(pid);
    const [{ data: t, error: te }, { data: p }, { data: s }] = await Promise.all([
      supabase.from("transactions").select("*").eq("portfolio_id", pid).order("trade_date"),
      supabase.from("prices").select("ticker,price_date,close").order("price_date"),
      supabase.from("securities").select("*"),
    ]);
    if (te) setMsg({ kind: "err", text: te.message });
    setTxns((t as Txn[]) || []);
    const pm: Record<string, number> = {};
    (p || []).forEach((r: any) => { pm[r.ticker] = Number(r.close); });
    setPrices(pm);
    const sm: Record<string, Security> = {};
    (s || []).forEach((r: any) => { sm[r.ticker] = r; });
    setSecs(sm);
  }

  async function handleAuth(e: React.FormEvent) {
    e.preventDefault(); setAuthMsg(null); setAuthBusy(true);
    try {
      if (authMode === "signup") {
        const { error } = await supabase.auth.signUp({ email, password });
        if (error) setAuthMsg(error.message);
        else setAuthMsg("Account created. Check your email to confirm, or sign in if confirmation is disabled.");
      } else {
        const { error } = await supabase.auth.signInWithPassword({ email, password });
        if (error) setAuthMsg(error.message);
      }
    } finally { setAuthBusy(false); }
  }

  async function addTxn(e: React.FormEvent) {
    e.preventDefault(); if (!portfolioId) return;
    const { error } = await supabase.from("transactions").insert({
      portfolio_id: portfolioId, user_id: session.user.id, trade_date: form.trade_date,
      ticker: form.ticker.toUpperCase(), txn_type: form.txn_type,
      quantity: form.quantity || 0, price: form.price || 0, fees: form.fees || 0,
      amount: form.amount === "" ? null : form.amount, currency: "INR", source: "manual",
    });
    if (error) { setMsg({ kind: "err", text: error.message }); return; }
    setForm({ ...form, ticker: "", quantity: "", price: "", fees: "", amount: "" });
    setMsg({ kind: "ok", text: "Transaction added." });
    loadAll();
  }

  async function importCsv(file: File) {
    if (!portfolioId) return;
    const text = await file.text();
    const lines = text.trim().split(/\r?\n/);
    const headers = lines[0].split(",").map(h => h.trim().toLowerCase());
    const rows: any[] = []; const bad: string[] = [];
    for (let i = 1; i < lines.length; i++) {
      const cols = lines[i].split(",").map(c => c.trim());
      if (!cols.some(c => c)) continue;
      const get = (names: string[]) => { for (const n of names) { const idx = headers.indexOf(n); if (idx >= 0) return cols[idx] || ""; } return ""; };
      const date = get(["date", "trade_date"]); const ticker = get(["ticker", "symbol"]); const type = get(["type", "txn_type"]).toUpperCase();
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !ticker || !["BUY", "SELL", "DIVIDEND", "DEPOSIT", "WITHDRAWAL", "FEE"].includes(type)) { bad.push("line " + (i + 1)); continue; }
      rows.push({ portfolio_id: portfolioId, user_id: session.user.id, trade_date: date, ticker: ticker.toUpperCase(), txn_type: type,
        quantity: Number(get(["quantity", "qty"]) || 0), price: Number(get(["price"]) || 0), fees: Number(get(["fees"]) || 0),
        amount: get(["amount"]) ? Number(get(["amount"])) : null, currency: get(["currency"]) || "INR", source: "csv" });
    }
    if (rows.length) { const { error } = await supabase.from("transactions").insert(rows); if (error) setMsg({ kind: "err", text: error.message }); }
    setMsg(bad.length ? { kind: "warn", text: `Imported ${rows.length} rows. Quarantined: ${bad.join(", ")}` } : { kind: "ok", text: `Imported ${rows.length} rows.` });
    loadAll();
  }

  const summary = useMemo(() => summarize(txns, prices, secs), [txns, prices, secs]);
  const sectorData = Object.entries(summary.allocation.by_sector).map(([name, w]) => ({ name, value: w }));
  const barData = summary.positions.map(p => ({ name: p.ticker, value: p.value ?? 0 }));

  if (!ready) return <div style={{ display: "grid", placeItems: "center", minHeight: "100vh", color: "var(--muted)" }}>Loading…</div>;

  /* ---------------- Auth screen ---------------- */
  if (!session) return (
    <div className="auth-shell">
      <aside className="auth-brand">
        <div className="brand">
          <div className="brand-mark">A</div>
          <div><div className="brand-name">Mini Aladdin</div><div className="brand-tag">Portfolio intelligence</div></div>
        </div>
        <div>
          <h1 className="auth-headline">Know what you own.<br /><span>Know what drives it.</span></h1>
          <p className="auth-sub">An open-source investment book of record with a factor-aware risk engine — event-sourced, auditable, and yours.</p>
          <div className="auth-features">
            <div className="auth-feature"><div className="auth-dot">◆</div><div><b>Single source of truth</b><small>Immutable transaction ledger with replayable projections.</small></div></div>
            <div className="auth-feature"><div className="auth-dot">◈</div><div><b>Portfolio analytics</b><small>Value, P&amp;L, allocation, XIRR — computed from your own data.</small></div></div>
            <div className="auth-feature"><div className="auth-dot">◇</div><div><b>Factor risk engine</b><small>Beta, sector, currency exposure and scenario stress tests.</small></div></div>
          </div>
        </div>
        <div style={{ color: "var(--muted-2)", fontSize: 12 }}>Open source · Self-hosted · MIT licence</div>
      </aside>
      <main className="auth-panel">
        <div className="auth-card">
          <h2>{authMode === "signin" ? "Welcome back" : "Create your account"}</h2>
          <p className="lead">{authMode === "signin" ? "Sign in to open your portfolio." : "Takes a few seconds. Your data stays yours."}</p>
          <form onSubmit={handleAuth} style={{ display: "grid", gap: 14 }}>
            <div className="field"><label>Email</label><input className="input" placeholder="you@example.com" type="email" required value={email} onChange={e => setEmail(e.target.value)} /></div>
            <div className="field"><label>Password</label><input className="input" placeholder="Minimum 6 characters" type="password" required minLength={6} value={password} onChange={e => setPassword(e.target.value)} /></div>
            <button className="btn" type="submit" disabled={authBusy} style={{ marginTop: 4 }}>{authBusy ? "Please wait…" : authMode === "signin" ? "Sign in" : "Create account"}</button>
          </form>
          {authMsg && <div className={`alert ${authMode === "signup" && authMsg.startsWith("Account created") ? "alert-ok" : "alert-err"} auth-msg`}>{authMsg}</div>}
          <p style={{ color: "var(--muted)", fontSize: 13, marginTop: 22, textAlign: "center" }}>
            {authMode === "signin" ? "New here? " : "Already have an account? "}
            <button className="btn-link" onClick={() => { setAuthMode(authMode === "signin" ? "signup" : "signin"); setAuthMsg(null); }}>
              {authMode === "signin" ? "Create an account" : "Sign in"}
            </button>
          </p>
        </div>
      </main>
    </div>
  );

  /* ---------------- App shell ---------------- */
  const emailStr: string = session.user.email || "user";
  const pnlClass = summary.total_pnl >= 0 ? "pos" : "neg";

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">A</div>
          <div><div className="brand-name">Mini Aladdin</div><div className="brand-tag">Portfolio OS</div></div>
        </div>
        <div>
          <div className="nav-label">Workspace</div>
          <nav className="nav">
            <button className={tab === "overview" ? "active" : ""} onClick={() => setTab("overview")}><span className="ico">◧</span> Overview</button>
            <button className={tab === "holdings" ? "active" : ""} onClick={() => setTab("holdings")}><span className="ico">◈</span> Holdings</button>
            <button className={tab === "transactions" ? "active" : ""} onClick={() => setTab("transactions")}><span className="ico">⇄</span> Transactions</button>
          </nav>
        </div>
        <div className="sidebar-foot">
          <div className="nav-label">Account</div>
          <div className="user-card">
            <div className="avatar">{emailStr.slice(0, 2).toUpperCase()}</div>
            <div style={{ minWidth: 0, flex: 1 }}>
              <div className="user-email">{emailStr}</div>
              <div className="user-role">Personal portfolio</div>
            </div>
            <button className="signout" title="Sign out" onClick={() => supabase.auth.signOut()}>⏻</button>
          </div>
        </div>
      </aside>

      <main className="main">
        <div className="topbar">
          <div>
            <h1 className="page-title">{tab === "overview" ? "Portfolio overview" : tab === "holdings" ? "Holdings" : "Transactions"}</h1>
            <p className="page-sub">As of {summary.as_of} · {summary.positions.length} position{summary.positions.length === 1 ? "" : "s"} · base currency INR</p>
          </div>
          <div className="top-actions">
            <button className="btn-ghost" onClick={() => loadAll()}>↻ Refresh</button>
            <button className="btn" onClick={() => setTab("transactions")}>+ Add transaction</button>
          </div>
        </div>

        {msg && <div className={`alert ${msg.kind === "ok" ? "alert-ok" : msg.kind === "warn" ? "alert-warn" : "alert-err"}`}>{msg.text}<button className="btn-link" style={{ float: "right" }} onClick={() => setMsg(null)}>Dismiss</button></div>}
        {summary.stale_prices.length > 0 && <div className="alert alert-warn">Stale prices (excluded from value): {summary.stale_prices.join(", ")}. Add prices or run the daily sync.</div>}

        {tab === "overview" && (
          <>
            <div className="stats">
              <div className="card stat">
                <div className="glow" style={{ background: "#f5c451" }} />
                <div className="stat-label">Total value</div>
                <div className="stat-value">{inr(summary.total_value)}</div>
                <div className="stat-foot">Invested {inr(summary.total_cost)}</div>
              </div>
              <div className="card stat">
                <div className="glow" style={{ background: summary.total_pnl >= 0 ? "#34d399" : "#fb7185" }} />
                <div className="stat-label">Total P&amp;L</div>
                <div className={`stat-value ${pnlClass}`}>{summary.total_pnl >= 0 ? "+" : ""}{inr(summary.total_pnl)}</div>
                <div className="stat-foot">Realized {inr(summary.realized_pnl)}</div>
              </div>
              <div className="card stat">
                <div className="glow" style={{ background: "#60a5fa" }} />
                <div className="stat-label">Unrealized P&amp;L</div>
                <div className={`stat-value ${summary.unrealized_pnl >= 0 ? "pos" : "neg"}`}>{summary.unrealized_pnl >= 0 ? "+" : ""}{inr(summary.unrealized_pnl)}</div>
                <div className="stat-foot">{summary.total_cost > 0 ? pct(summary.unrealized_pnl / summary.total_cost) : "—"} on cost</div>
              </div>
              <div className="card stat">
                <div className="glow" style={{ background: "#c084fc" }} />
                <div className="stat-label">XIRR</div>
                <div className={`stat-value ${(summary.xirr ?? 0) >= 0 ? "pos" : "neg"}`}>{summary.xirr == null ? "—" : pct(summary.xirr)}</div>
                <div className="stat-foot">Money-weighted annualized</div>
              </div>
            </div>

            <div className="two">
              <div className="card">
                <div className="card-title"><h3>Allocation by sector</h3><span>{sectorData.length} sector{sectorData.length === 1 ? "" : "s"}</span></div>
                {sectorData.length === 0 ? <div className="empty"><div className="empty-icon">◔</div>No holdings to show yet.</div> : (
                  <>
                    <div style={{ height: 240 }}>
                      <ResponsiveContainer width="100%" height="100%">
                        <PieChart>
                          <Pie data={sectorData} dataKey="value" nameKey="name" innerRadius={62} outerRadius={96} paddingAngle={3} stroke="none">
                            {sectorData.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
                          </Pie>
                          <Tooltip formatter={(v: number) => pct(v)} contentStyle={{ background: "#0f172a", border: "1px solid rgba(148,163,184,.24)", borderRadius: 10, color: "#f1f5f9", fontSize: 12 }} />
                        </PieChart>
                      </ResponsiveContainer>
                    </div>
                    <div className="legend">
                      {sectorData.map((s, i) => <span key={s.name}><b style={{ color: COLORS[i % COLORS.length] }}>●</b> {s.name} · {pct(s.value)}</span>)}
                    </div>
                  </>
                )}
              </div>

              <div className="card">
                <div className="card-title"><h3>Position values</h3><span>INR</span></div>
                {barData.length === 0 ? <div className="empty"><div className="empty-icon">▥</div>Add transactions to see positions.</div> : (
                  <div style={{ height: 270 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={barData} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,.10)" vertical={false} />
                        <XAxis dataKey="name" tick={{ fill: "#8b9bb4", fontSize: 11 }} axisLine={false} tickLine={false} />
                        <YAxis tick={{ fill: "#8b9bb4", fontSize: 11 }} axisLine={false} tickLine={false} tickFormatter={(v: number) => "₹" + Math.round(v / 1000) + "k"} />
                        <Tooltip formatter={(v: number) => inr(v)} cursor={{ fill: "rgba(148,163,184,.06)" }} contentStyle={{ background: "#0f172a", border: "1px solid rgba(148,163,184,.24)", borderRadius: 10, color: "#f1f5f9", fontSize: 12 }} />
                        <Bar dataKey="value" fill="#f5c451" radius={[6, 6, 0, 0]} maxBarSize={48} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </div>
            </div>

            <div className="card">
              <div className="card-title"><h3>Top holdings</h3><button className="btn-link" onClick={() => setTab("holdings")}>View all →</button></div>
              <HoldingsTable positions={summary.positions.slice(0, 6)} />
            </div>
          </>
        )}

        {tab === "holdings" && (
          <div className="card">
            <div className="card-title"><h3>All holdings</h3><span>{summary.positions.length} positions</span></div>
            <HoldingsTable positions={summary.positions} />
          </div>
        )}

        {tab === "transactions" && (
          <>
            <div className="two-even">
              <div className="card">
                <div className="card-title"><h3>Add transaction</h3><span>Manual entry</span></div>
                <form onSubmit={addTxn} className="form-grid">
                  <div className="field"><label>Date</label><input className="input" type="date" value={form.trade_date} onChange={e => setForm({ ...form, trade_date: e.target.value })} /></div>
                  <div className="field"><label>Ticker</label><input className="input" placeholder="RELIANCE" required value={form.ticker} onChange={e => setForm({ ...form, ticker: e.target.value })} /></div>
                  <div className="field"><label>Type</label>
                    <select className="input" value={form.txn_type} onChange={e => setForm({ ...form, txn_type: e.target.value })}>
                      {["BUY", "SELL", "DIVIDEND", "DEPOSIT", "WITHDRAWAL", "FEE"].map(t => <option key={t}>{t}</option>)}
                    </select>
                  </div>
                  <div className="field"><label>Quantity</label><input className="input" placeholder="10" type="number" step="any" value={form.quantity} onChange={e => setForm({ ...form, quantity: e.target.value })} /></div>
                  <div className="field"><label>Price</label><input className="input" placeholder="2500" type="number" step="any" value={form.price} onChange={e => setForm({ ...form, price: e.target.value })} /></div>
                  <div className="field"><label>Fees</label><input className="input" placeholder="0" type="number" step="any" value={form.fees} onChange={e => setForm({ ...form, fees: e.target.value })} /></div>
                  <div className="field span2"><label>Amount (cash events only)</label><input className="input" placeholder="Dividend / deposit / withdrawal amount" type="number" step="any" value={form.amount} onChange={e => setForm({ ...form, amount: e.target.value })} /></div>
                  <button className="btn span2" type="submit">Add transaction</button>
                </form>
              </div>

              <div className="card">
                <div className="card-title"><h3>Import broker CSV</h3><span>Validation on</span></div>
                <div className="dropzone" onDragOver={e => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
                  onDrop={e => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files?.[0]; if (f) importCsv(f); }}
                  style={drag ? { borderColor: "rgba(245,196,81,.7)", background: "rgba(245,196,81,.06)" } : undefined}>
                  <div style={{ fontSize: 22, marginBottom: 6 }}>⇪</div>
                  <div style={{ color: "#dbe4f0", marginBottom: 4 }}>Drop a CSV here</div>
                  <div style={{ fontSize: 12, marginBottom: 12 }}>or</div>
                  <label className="btn" style={{ display: "inline-block", cursor: "pointer" }}>
                    Choose file<input type="file" accept=".csv" style={{ display: "none" }} onChange={e => { const f = e.target.files?.[0]; if (f) importCsv(f); e.target.value = ""; }} />
                  </label>
                </div>
                <div style={{ marginTop: 14 }}>
                  <div className="nav-label" style={{ padding: 0 }}>Expected columns</div>
                  <code style={{ display: "block", background: "rgba(6,9,16,.6)", border: "1px solid var(--line)", borderRadius: 9, padding: "9px 11px", fontSize: 11.5, color: "#fde68a", overflowX: "auto" }}>date, ticker, type, quantity, price, fees, amount</code>
                  <p style={{ color: "var(--muted)", fontSize: 12.5, lineHeight: 1.6, marginTop: 10 }}>Bad rows are quarantined — one malformed line never breaks the import. Header names are flexible (e.g. <em>symbol</em>, <em>qty</em>, <em>trade_date</em>).</p>
                </div>
              </div>
            </div>

            <div className="card">
              <div className="card-title"><h3>Transaction ledger</h3><span>{txns.length} record{txns.length === 1 ? "" : "s"}</span></div>
              {txns.length === 0 ? <div className="empty"><div className="empty-icon">⇄</div>No transactions yet.</div> : (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>Date</th><th>Ticker</th><th>Type</th><th className="right">Qty</th><th className="right">Price</th><th className="right">Fees</th><th className="right">Amount</th><th>Source</th></tr></thead>
                    <tbody>
                      {[...txns].reverse().map((t, i) => (
                        <tr key={(t.id as string) || i}>
                          <td>{t.trade_date}</td>
                          <td><b>{t.ticker}</b></td>
                          <td><span className={"pill " + (t.txn_type === "BUY" ? "pill-buy" : t.txn_type === "SELL" ? "pill-sell" : "pill-other")}>{t.txn_type}</span></td>
                          <td className="right">{Number(t.quantity)}</td>
                          <td className="right">{inr(Number(t.price))}</td>
                          <td className="right">{inr(Number(t.fees || 0))}</td>
                          <td className="right">{t.amount == null ? "—" : inr(Number(t.amount))}</td>
                          <td style={{ color: "var(--muted-2)", fontSize: 12 }}>{(t as any).source || "manual"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </>
        )}
      </main>
    </div>
  );
}

function HoldingsTable({ positions }: { positions: any[] }) {
  if (positions.length === 0) return <div className="empty"><div className="empty-icon">◈</div>No holdings yet — add a transaction or import a CSV.</div>;
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Asset</th><th>Sector</th><th className="right">Qty</th><th className="right">Avg cost</th><th className="right">Price</th><th className="right">Value</th><th className="right">Unrealized P&amp;L</th></tr></thead>
        <tbody>
          {positions.map((p: any) => (
            <tr key={p.ticker}>
              <td>
                <div className="ticker-cell">
                  <div className="ticker-badge">{initials(p.ticker)}</div>
                  <div><span className="ticker-name">{p.ticker}</span><span className="ticker-sub">{p.asset_type}</span></div>
                </div>
              </td>
              <td><span className={"pill " + (p.asset_type === "etf" ? "pill-etf" : p.asset_type === "mutual_fund" ? "pill-mf" : "pill-stock")}>{p.sector}</span></td>
              <td className="right">{Number(p.qty).toLocaleString("en-IN", { maximumFractionDigits: 4 })}</td>
              <td className="right">{inr(p.avg_cost)}</td>
              <td className="right">{inr(p.price)}</td>
              <td className="right"><b>{inr(p.value)}</b></td>
              <td className={"right " + ((p.unrealized_pnl ?? 0) >= 0 ? "pos" : "neg")}>{(p.unrealized_pnl ?? 0) >= 0 ? "+" : ""}{inr(p.unrealized_pnl)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
