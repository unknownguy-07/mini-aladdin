"use client";
import { useEffect, useMemo, useState } from "react";
import { PieChart, Pie, Cell, Tooltip, ResponsiveContainer, BarChart, Bar, XAxis, YAxis, CartesianGrid } from "recharts";
import { supabase } from "../lib/supabase";
import { summarize, type Txn, type Security } from "../lib/analytics";
import RiskPanel from "../components/RiskPanel";
import GlobalMarketsPanel from "../components/GlobalMarketsPanel";

const LIGHT_COLORS = ["#111827", "#4b5563", "#9ca3af", "#d1d5db", "#0f766e", "#64748b", "#cbd5e1"];
const DARK_COLORS = ["#f5f5f5", "#a3a3a3", "#737373", "#d4d4d4", "#2dd4bf", "#9ca3af", "#525252"];
const inr = (n: number | null | undefined) => n == null ? "—" : "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: 0 });
const pct = (n: number) => (n * 100).toFixed(1) + "%";

type Tab = "overview" | "holdings" | "risk" | "global" | "transactions";
type Theme = "light" | "dark";

const CHART = {
  light: {
    colors: LIGHT_COLORS,
    tip: { background: "#ffffff", border: "1px solid #e5e7eb", borderRadius: 6, color: "#111827", fontSize: 12, boxShadow: "0 4px 12px rgba(0,0,0,.06)" },
    pieStroke: "#ffffff",
    grid: "#eef0f3",
    axis: "#6b7280",
    axisLine: "#e5e7eb",
    cursor: "#f3f4f6",
    bar: "#111827",
  },
  dark: {
    colors: DARK_COLORS,
    tip: { background: "#111111", border: "1px solid #2a2a2a", borderRadius: 6, color: "#f5f5f5", fontSize: 12, boxShadow: "0 4px 14px rgba(0,0,0,.7)" },
    pieStroke: "#0a0a0a",
    grid: "#181818",
    axis: "#8f8f8f",
    axisLine: "#262626",
    cursor: "#161616",
    bar: "#f5f5f5",
  },
} as const;

function ThemeToggle({ theme, onToggle, className }: { theme: Theme | null; onToggle: () => void; className?: string }) {
  const dark = theme === "dark";
  return (
    <button
      type="button"
      className={"theme-toggle" + (className ? " " + className : "")}
      onClick={onToggle}
      title={dark ? "Switch to light mode" : "Switch to dark mode"}
      aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
    >
      {dark ? (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
        </svg>
      ) : (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
        </svg>
      )}
    </button>
  );
}

const DEMO_EMAIL = "demo@mini-aladdin.dev";
const DEMO_PASSWORD = "demo2027";

export default function Home() {
  const [session, setSession] = useState<any>(null);
  const [ready, setReady] = useState(false);
  const [email, setEmail] = useState(""); const [password, setPassword] = useState("");
  const [authMode, setAuthMode] = useState<"signin" | "signup">("signin");
  const [authMsg, setAuthMsg] = useState<string | null>(null);
  const [authOk, setAuthOk] = useState(false);
  const [authBusy, setAuthBusy] = useState(false);
  const [portfolioId, setPortfolioId] = useState<string | null>(null);
  const [txns, setTxns] = useState<Txn[]>([]);
  const [prices, setPrices] = useState<Record<string, number>>({});
  const [secs, setSecs] = useState<Record<string, Security>>({});
  const [msg, setMsg] = useState<{ kind: "ok" | "err" | "warn"; text: string } | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [drag, setDrag] = useState(false);
  const [theme, setTheme] = useState<Theme | null>(null);
  const [form, setForm] = useState({ trade_date: new Date().toISOString().slice(0, 10), ticker: "", txn_type: "BUY", quantity: "", price: "", fees: "", amount: "" });

  useEffect(() => {
    let stored: string | null = null;
    try { stored = localStorage.getItem("ma-theme"); } catch {}
    const initial: Theme = stored === "dark" || stored === "light"
      ? stored
      : (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    setTheme(initial);
  }, []);

  useEffect(() => {
    if (!theme) return;
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem("ma-theme", theme); } catch {}
  }, [theme]);

  const toggleTheme = () => setTheme(t => (t === "dark" ? "light" : "dark"));
  const isDark = theme === "dark";
  const chart = isDark ? CHART.dark : CHART.light;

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
    (p || []).forEach((r: any) => {
      const c = Number(r.close);
      // Ignore non-finite closes (a stray NaN row must not overwrite a good price).
      if (Number.isFinite(c) && c > 0) pm[r.ticker] = c;
    });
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
        if (error) { setAuthMsg(error.message); setAuthOk(false); }
        else { setAuthMsg("Account created. Check your email to confirm, or sign in if confirmation is disabled."); setAuthOk(true); }
      } else {
        const { error } = await supabase.auth.signInWithPassword({ email, password });
        if (error) { setAuthMsg(error.message); setAuthOk(false); }
      }
    } finally { setAuthBusy(false); }
  }

  async function signInDemo() {
    setAuthMsg(null); setAuthBusy(true);
    try {
      const { error } = await supabase.auth.signInWithPassword({ email: DEMO_EMAIL, password: DEMO_PASSWORD });
      if (error) { setAuthMsg("Demo sign-in failed: " + error.message); setAuthOk(false); }
    } finally { setAuthBusy(false); }
  }

  async function addTxn(e: React.FormEvent) {
    e.preventDefault(); if (!portfolioId) return;
    const isCA = form.txn_type === "SPLIT" || form.txn_type === "BONUS";
    if (isCA && !(Number(form.quantity) > 0)) {
      setMsg({ kind: "err", text: "SPLIT / BONUS needs a ratio greater than 0 in Quantity (e.g. 2 for a 1:2 split or 1:1 bonus)." });
      return;
    }
    const { error } = await supabase.from("transactions").insert({
      portfolio_id: portfolioId, user_id: session.user.id, trade_date: form.trade_date,
      ticker: form.ticker.toUpperCase(), txn_type: form.txn_type,
      quantity: form.quantity || 0, price: isCA ? 0 : (form.price || 0), fees: isCA ? 0 : (form.fees || 0),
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
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !ticker || !["BUY", "SELL", "SPLIT", "BONUS", "DIVIDEND", "DEPOSIT", "WITHDRAWAL", "FEE"].includes(type)) { bad.push("line " + (i + 1)); continue; }
      const quantity = Number(get(["quantity", "qty"]) || 0);
      const isCA = type === "SPLIT" || type === "BONUS";
      if (isCA && !(quantity > 0)) { bad.push("line " + (i + 1)); continue; }
      rows.push({ portfolio_id: portfolioId, user_id: session.user.id, trade_date: date, ticker: ticker.toUpperCase(), txn_type: type,
        quantity, price: isCA ? 0 : Number(get(["price"]) || 0), fees: isCA ? 0 : Number(get(["fees"]) || 0),
        amount: get(["amount"]) ? Number(get(["amount"])) : null, currency: get(["currency"]) || "INR", source: "csv" });
    }
    if (rows.length) { const { error } = await supabase.from("transactions").insert(rows); if (error) setMsg({ kind: "err", text: error.message }); }
    setMsg(bad.length ? { kind: "warn", text: `Imported ${rows.length} rows. Skipped invalid rows: ${bad.join(", ")}` } : { kind: "ok", text: `Imported ${rows.length} rows.` });
    loadAll();
  }

  const summary = useMemo(() => summarize(txns, prices, secs), [txns, prices, secs]);
  const sectorData = Object.entries(summary.allocation.by_sector).map(([name, w]) => ({ name, value: w }));
  const barData = summary.positions.map(p => ({ name: p.ticker, value: p.value ?? 0 }));

  if (!ready) return <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", color: "var(--muted)" }}>Loading…</div>;

  /* ---------------- Auth ---------------- */
  if (!session) return (
    <div className="auth-page">
      <ThemeToggle theme={theme} onToggle={toggleTheme} className="auth-theme-toggle" />
      <div className="auth-brand"><div className="mark">M</div><span>Mini Aladdin</span></div>
      <div className="auth-card">
        <h2>{authMode === "signin" ? "Sign in" : "Create account"}</h2>
        <p className="lead">{authMode === "signin" ? "Access your portfolio." : "Start tracking your portfolio."}</p>
        <form onSubmit={handleAuth} style={{ display: "grid", gap: 14 }}>
          <div className="field"><label>Email</label><input className="input" placeholder="you@example.com" type="email" required value={email} onChange={e => setEmail(e.target.value)} /></div>
          <div className="field"><label>Password</label><input className="input" placeholder="At least 6 characters" type="password" required minLength={6} value={password} onChange={e => setPassword(e.target.value)} /></div>
          <button className="btn" type="submit" disabled={authBusy}>{authBusy ? "Please wait…" : authMode === "signin" ? "Sign in" : "Create account"}</button>
        </form>
        <div className="auth-divider"><span>or</span></div>
        <button className="btn btn-demo" onClick={signInDemo} disabled={authBusy} style={{ width: "100%" }}>
          {authBusy ? "Please wait…" : "Try the demo portfolio"}
        </button>
        {authMsg && <div className={`alert ${authOk ? "alert-ok" : "alert-err"}`} style={{ marginTop: 14, marginBottom: 0 }}>{authMsg}</div>}
        <div className="auth-footer">
          {authMode === "signin" ? "Don't have an account? " : "Already have an account? "}
          <button className="btn-link" onClick={() => { setAuthMode(authMode === "signin" ? "signup" : "signin"); setAuthMsg(null); }}>
            {authMode === "signin" ? "Create one" : "Sign in"}
          </button>
        </div>
      </div>
      <div className="auth-note"><span>Open source</span><span>Event-sourced ledger</span><span>Self-hosted</span></div>
      <p className="auth-disclaimer">Analytics and educational tool only — not investment advice.</p>
    </div>
  );

  const emailStr: string = session.user.email || "user";
  const isDemo = session.user.email === DEMO_EMAIL;
  const daily = { overview: "Overview", holdings: "Holdings", risk: "Risk", global: "Global Markets", transactions: "Transactions" } as const;

  return (
    <div className="shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand"><div className="mark">M</div><span className="brand-name">Mini Aladdin</span></div>
          <nav className="topnav">
            {(["overview", "holdings", "risk", "global", "transactions"] as Tab[]).map(t => (
              <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>{daily[t]}</button>
            ))}
          </nav>
          <div className="account">
            <span className="account-email">{emailStr}</span>
            <ThemeToggle theme={theme} onToggle={toggleTheme} />
            <button className="btn-link-muted" onClick={() => supabase.auth.signOut()}>Sign out</button>
          </div>
        </div>
      </header>

      {isDemo && (
        <div className="demo-banner">
          You are viewing the <strong>demo portfolio</strong> — sample holdings, including a
          1:2 split and a 1:1 bonus. Everything is writable; create your own account to keep your data.
        </div>
      )}

      <main className="main">
        <div className="page-head">
          <div>
            <h1 className="page-title">{daily[tab]}</h1>
            <p className="page-sub">As of {summary.as_of} · {summary.positions.length} position{summary.positions.length === 1 ? "" : "s"} · INR</p>
          </div>
          <div className="page-actions">
            <button className="btn-ghost" onClick={() => loadAll()}>Refresh</button>
            <button className="btn" onClick={() => setTab("transactions")}>Add transaction</button>
          </div>
        </div>

        {msg && <div className={`alert alert-${msg.kind}`}><span>{msg.text}</span><button className="btn-link-muted" onClick={() => setMsg(null)}>Dismiss</button></div>}
        {summary.stale_prices.length > 0 && <div className="alert alert-warn"><span>No current price for: {summary.stale_prices.join(", ")}. These positions are excluded from total value.<Info side="left" text="A stale price means there is no price stored for this ticker yet. The holding still exists, but it cannot be valued until a price is added or the daily sync runs." /></span></div>}

        {tab === "overview" && (
          <>
            <div className="stats">
              <div className="card stat">
                <div className="stat-label">Total value<Info side="left" text="Current market value of everything you hold: quantity × latest stored price, in INR. Positions with no price are excluded and flagged." /></div>
                <div className="stat-value">{inr(summary.total_value)}</div>
                <div className="stat-foot">Invested {inr(summary.total_cost)}<Info side="left" text="Total cost of your current holdings: purchase price × quantity plus fees paid, less the cost of anything sold." /></div>
              </div>
              <div className="card stat">
                <div className="stat-label">Total P&amp;L<Info text="Total profit or loss = unrealized P&L (open positions) + realized P&L (closed/sold), after fees." /></div>
                <div className={`stat-value ${summary.total_pnl >= 0 ? "pos" : "neg"}`}>{inr(summary.total_pnl)}</div>
                <div className="stat-foot">Realized {inr(summary.realized_pnl)}<Info text="Profit or loss locked in from sells: sale proceeds minus fees minus the average cost of the units sold." /></div>
              </div>
              <div className="card stat">
                <div className="stat-label">Unrealized P&amp;L<Info text="Paper gain or loss on holdings you still own: current market value minus your cost basis." /></div>
                <div className={`stat-value ${summary.unrealized_pnl >= 0 ? "pos" : "neg"}`}>{inr(summary.unrealized_pnl)}</div>
                <div className="stat-foot">{summary.total_cost > 0 ? pct(summary.unrealized_pnl / summary.total_cost) : "—"} on cost<Info text="Unrealized P&L as a percentage of the total cost invested in current holdings." /></div>
              </div>
              <div className="card stat">
                <div className="stat-label">XIRR<Info side="right" text="Extended Internal Rate of Return. Annualized return that accounts for the exact timing and size of every cash flow (buys, sells, dividends). Money-weighted, so deposits and withdrawals affect it fairly." /></div>
                <div className={`stat-value ${(summary.xirr ?? 0) >= 0 ? "pos" : "neg"}`}>{summary.xirr == null ? "—" : pct(summary.xirr)}</div>
                <div className="stat-foot">Money-weighted, annualized</div>
              </div>
            </div>

            <div className="two">
              <div className="card">
                <div className="card-title"><h3>Allocation by sector<Info text="Each slice is the share of your portfolio's current market value sitting in that sector, using the sector tag on each security." /></h3><span>{sectorData.length} sector{sectorData.length === 1 ? "" : "s"}</span></div>
                {sectorData.length === 0 ? <div className="empty">No holdings yet.</div> : (
                  <>
                    <div style={{ height: 228 }}>
                      <ResponsiveContainer width="100%" height="100%">
                        <PieChart>
                          <Pie data={sectorData} dataKey="value" nameKey="name" innerRadius={58} outerRadius={88} paddingAngle={2} stroke={chart.pieStroke} strokeWidth={2}>
                            {sectorData.map((_, i) => <Cell key={i} fill={chart.colors[i % chart.colors.length]} />)}
                          </Pie>
                          <Tooltip formatter={(v: number) => pct(v)} contentStyle={chart.tip} />
                        </PieChart>
                      </ResponsiveContainer>
                    </div>
                    <div className="legend">
                      {sectorData.map((s, i) => <span key={s.name}><i style={{ background: chart.colors[i % chart.colors.length] }} />{s.name} · {pct(s.value)}</span>)}
                    </div>
                    {Object.keys(summary.allocation.by_asset_class).length > 0 && (
                      <div style={{ marginTop: 14, paddingTop: 12, borderTop: "1px solid var(--line)" }}>
                        <div className="stat-label" style={{ marginBottom: 6 }}>By asset class<Info text="Share of portfolio value by instrument type — stock, ETF, mutual fund, bond or cash. Useful for checking diversification across asset classes rather than sectors." /></div>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 18px", fontSize: 12, color: "var(--text-2)", fontVariantNumeric: "tabular-nums" }}>
                          {Object.entries(summary.allocation.by_asset_class).map(([k, v]) => (
                            <span key={k}><span style={{ color: "var(--muted-2)" }}>{k}</span> {pct(v)}</span>
                          ))}
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>

              <div className="card">
                <div className="card-title"><h3>Position values<Info text="Current market value of each individual holding: quantity × latest stored price, in INR." /></h3><span>INR</span></div>
                {barData.length === 0 ? <div className="empty">Add a transaction to see positions.</div> : (
                  <div style={{ height: 262 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={barData} margin={{ top: 8, right: 4, left: 0, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="0" stroke={chart.grid} vertical={false} />
                        <XAxis dataKey="name" tick={{ fill: chart.axis, fontSize: 11 }} axisLine={{ stroke: chart.axisLine }} tickLine={false} />
                        <YAxis tick={{ fill: chart.axis, fontSize: 11 }} axisLine={false} tickLine={false} tickFormatter={(v: number) => "₹" + Math.round(v / 1000) + "k"} />
                        <Tooltip formatter={(v: number) => inr(v)} cursor={{ fill: chart.cursor }} contentStyle={chart.tip} />
                        <Bar dataKey="value" fill={chart.bar} radius={[3, 3, 0, 0]} maxBarSize={42} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </div>
            </div>

            <div className="card">
              <div className="card-title"><h3>Holdings</h3><button className="btn-link-muted" onClick={() => setTab("holdings")}>View all</button></div>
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

        {tab === "risk" && <RiskPanel portfolioId={portfolioId} dark={isDark} />}

        {tab === "global" && <GlobalMarketsPanel dark={isDark} />}

        {tab === "transactions" && (
          <>
            <div className="two-even">
              <div className="card">
                <div className="card-title"><h3>Add transaction</h3><span>Manual entry</span></div>
                <form onSubmit={addTxn} className="form-grid">
                  <div className="field"><label>Date</label><input className="input" type="date" value={form.trade_date} onChange={e => setForm({ ...form, trade_date: e.target.value })} /></div>
                  <div className="field"><label>Ticker<Info side="left" text="The exchange symbol of the security, e.g. RELIANCE, TCS, HDFCBANK, INFY, NIFTYBEES. It must match the ticker in the securities table for prices and sector data to apply." /></label><input className="input" placeholder="RELIANCE" required value={form.ticker} onChange={e => setForm({ ...form, ticker: e.target.value })} /></div>
                  <div className="field"><label>Type<Info text="BUY / SELL: purchase or sell a security (enter quantity and price). DIVIDEND / WITHDRAWAL: cash received (enter amount). DEPOSIT / FEE: cash added or paid (enter amount). SPLIT / BONUS: corporate action — enter the ratio applied to your existing units (2 for a 1:2 split or a 1:1 bonus). No cash moves; units multiply and average cost per unit falls." /></label>
                    <select className="input" value={form.txn_type} onChange={e => setForm({ ...form, txn_type: e.target.value })}>
                      {["BUY", "SELL", "SPLIT", "BONUS", "DIVIDEND", "DEPOSIT", "WITHDRAWAL", "FEE"].map(t => <option key={t}>{t}</option>)}
                    </select>
                  </div>
                  <div className="field"><label>{form.txn_type === "SPLIT" || form.txn_type === "BONUS" ? "Ratio" : "Quantity"}<Info side="left" text={form.txn_type === "SPLIT" || form.txn_type === "BONUS" ? "The ratio applied to your existing units of this security: 2 for a 1:2 split or a 1:1 bonus, 1.5 for a 1:2 bonus. Your total cost stays the same, so the average cost per unit falls. Price and fees are ignored." : "Number of units, shares or ETF units bought or sold. Ignored for cash events like dividends and fees."} /></label><input className="input" placeholder={form.txn_type === "SPLIT" || form.txn_type === "BONUS" ? "2" : "10"} type="number" step="any" value={form.quantity} onChange={e => setForm({ ...form, quantity: e.target.value })} /></div>
                  <div className="field"><label>Price<Info text="Price per unit at the time of the trade, in INR. For a BUY, this is what you paid; for a SELL, what you received." /></label><input className="input" placeholder="2500" type="number" step="any" value={form.price} onChange={e => setForm({ ...form, price: e.target.value })} /></div>
                  <div className="field"><label>Fees<Info side="left" text="Brokerage, taxes and other charges on this transaction. Fees reduce your returns and are added to buy cost or deducted from sale proceeds." /></label><input className="input" placeholder="0" type="number" step="any" value={form.fees} onChange={e => setForm({ ...form, fees: e.target.value })} /></div>
                  <div className="field span2"><label>Amount (cash events only)<Info text="For DIVIDEND, DEPOSIT, WITHDRAWAL or FEE: the total cash amount in INR. Leave blank for BUY and SELL, where cash is calculated from quantity × price." /></label><input className="input" placeholder="Optional" type="number" step="any" value={form.amount} onChange={e => setForm({ ...form, amount: e.target.value })} /></div>
                  <button className="btn span2" type="submit">Add transaction</button>
                </form>
              </div>

              <div className="card">
                <div className="card-title"><h3>Import CSV</h3><span>Broker export</span></div>
                <div className="dropzone" onDragOver={e => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
                  onDrop={e => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files?.[0]; if (f) importCsv(f); }}
                  style={drag ? { borderColor: "var(--muted)", background: "var(--hover-2)" } : undefined}>
                  <div style={{ marginBottom: 10 }}>Drop a CSV file here, or</div>
                  <label className="btn" style={{ display: "inline-block", cursor: "pointer" }}>
                    Choose file<input type="file" accept=".csv" style={{ display: "none" }} onChange={e => { const f = e.target.files?.[0]; if (f) importCsv(f); e.target.value = ""; }} />
                  </label>
                </div>
                <div style={{ marginTop: 14 }}>
                  <div className="stat-label" style={{ marginBottom: 6 }}>Columns<Info text="CSV must include date, ticker and type. quantity, price, fees and amount are optional. Accepted types: BUY, SELL, SPLIT, BONUS, DIVIDEND, DEPOSIT, WITHDRAWAL, FEE. For SPLIT/BONUS, quantity is the ratio applied to existing units (2 = 1:2 split or 1:1 bonus) and price is ignored. Dates must be YYYY-MM-DD." /></div>
                  <code className="code-line">date, ticker, type, quantity, price, fees, amount</code>
                  <p style={{ color: "var(--muted)", fontSize: 12.5, lineHeight: 1.6, marginTop: 10, marginBottom: 0 }}>
                    Header names are flexible (e.g. symbol, qty, trade_date). Invalid rows are skipped and reported — a bad line never breaks the import.
                  </p>
                </div>
              </div>
            </div>

            <div className="card">
              <div className="card-title"><h3>Transaction history</h3><span>{txns.length} record{txns.length === 1 ? "" : "s"}</span></div>
              {txns.length === 0 ? <div className="empty">No transactions yet.</div> : (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>Date<Info side="left" text="Trade date: the day the transaction took effect, used for ordering and for XIRR cash-flow timing." /></th><th>Ticker</th><th>Type</th><th className="right">Qty</th><th className="right">Price</th><th className="right">Fees</th><th className="right">Amount<Info text="Cash amount for dividends, deposits, withdrawals and fees. Blank for buys and sells." /></th><th>Source<Info side="right" text="Where the record came from: manual entry, CSV import, or a connected broker sync." /></th></tr></thead>
                    <tbody>
                      {[...txns].reverse().map((t, i) => (
                        <tr key={(t.id as string) || i}>
                          <td>{t.trade_date}</td>
                          <td><span className="asset-ticker">{t.ticker}</span></td>
                          <td><span className={"tag " + (t.txn_type === "BUY" ? "tag-buy" : t.txn_type === "SELL" ? "tag-sell" : t.txn_type === "SPLIT" || t.txn_type === "BONUS" ? "tag-ca" : "tag-neutral")}>{t.txn_type}</span></td>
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

      <footer className="page-foot">Analytics and educational tool only — not investment advice.</footer>
    </div>
  );
}

function Info({ text, side }: { text: string; side?: "left" | "right" }) {
  return (
    <span className={"info" + (side === "left" ? " info-left" : side === "right" ? " info-right" : "")} tabIndex={0} role="note" aria-label={text} data-tip={text}>i</span>
  );
}

function HoldingsTable({ positions }: { positions: any[] }) {
  if (positions.length === 0) return <div className="empty">No holdings yet. Add a transaction or import a CSV.</div>;
  return (
    <div className="table-wrap">
      <table>
        <thead><tr>
          <th>Asset<Info side="left" text="The security you hold (ticker) and its instrument type, e.g. stock, ETF or mutual fund." /></th>
          <th>Sector<Info text="Business sector the security belongs to (e.g. Energy, IT, Financials). Used for allocation charts." /></th>
          <th className="right">Qty<Info text="Units currently held. Buys add units; sells remove them." /></th>
          <th className="right">Avg cost<Info text="Average price paid per unit still held, including fees and adjusted for any shares already sold." /></th>
          <th className="right">Price<Info text="Latest stored market price per unit. Used to value the position." /></th>
          <th className="right">Value<Info text="Current market value of this position: quantity × latest price." /></th>
          <th className="right">Unrealized P&amp;L<Info side="right" text="Paper gain or loss on this holding: current value minus its cost basis. Not realized until you sell." /></th>
        </tr></thead>
        <tbody>
          {positions.map((p: any) => (
            <tr key={p.ticker}>
              <td><div className="asset-cell"><span className="asset-ticker">{p.ticker}</span><span className="asset-sub">{p.asset_type}</span></div></td>
              <td><span className="tag tag-neutral" style={{ textTransform: "none" }}>{p.sector}</span></td>
              <td className="right">{Number(p.qty).toLocaleString("en-IN", { maximumFractionDigits: 4 })}</td>
              <td className="right">{inr(p.avg_cost)}</td>
              <td className="right">{inr(p.price)}</td>
              <td className="right" style={{ color: "var(--text)", fontWeight: 500 }}>{inr(p.value)}</td>
              <td className={"right " + ((p.unrealized_pnl ?? 0) >= 0 ? "pos" : "neg")}>{inr(p.unrealized_pnl)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
