import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight, ClipboardCheck, Clock, Disc3, Flame, MessageSquare, PackageX, RefreshCw, Send, Truck,
} from "lucide-react";
import { toast } from "@/components/Toaster";
import { call, fmtDate, fmtKg, fmtNum, refreshAll, todayISO, useApi, type ApiState } from "@/portal/api";

/**
 * Admin Dashboard, from Hetvi's note of 4 Dec 2026: short stock (< 600), orders waiting for
 * confirmation, bobbins not back 10 days after delivery, deliveries by driver, purchase
 * orders not come after 7 days, and an internal chat. Every row opens the screen it
 * comes from.
 */

const API = "mahaveermetalic.mahaveer_metallic.api.admin_dashboard";

type Rules = { short_stock_kg: number; purchase_late_days: number; bobbin_return_days: number };
type StockRow = { colour: string; stock: number; rolls: number; finished: number; on_order: number; last_moved: string | null };
type PendingOrder = {
  name: string; party_name: string; colours: string; ordered_weight: number; ordered_box: number;
  transaction_date: string; delivery_date: string | null; approval: string; placed_via: string | null; urgent: boolean; days: number;
};
type BobbinRow = {
  party: string; party_name: string; pcs: number; box: number; all_pcs: number; oldest: string; days: number;
  bobbins: { bobbin: string; pcs: number; box: number }[]; challans: string[]; more_challans: number;
};
type LatePo = {
  name: string; order_no: string; supplier: string; color: string; sales_order: string | null; qty_kg: number;
  received: number; pending: number; order_date: string; delivery_date: string | null; days: number; urgent: boolean;
};
type Summary = {
  rules: Rules; short_stock: StockRow[]; pending_orders: PendingOrder[]; bobbins: BobbinRow[];
  late_purchase: LatePo[]; chat_unread: number;
};
type DriverChallan = {
  name: string; challan_no: string; party_name: string; company_name?: string; weight: number; box: number;
  orders: string; vehicle_no?: string; colours: string;
};
type DriverGroup = { driver: string; challans: DriverChallan[]; weight: number; box: number; parties: number };
type Drivers = { day: string; drivers: DriverGroup[]; challans: number; weight: number };
type ChatMsg = { name: string; message: string; sender: string; sender_name: string; at: string; mine: boolean };
type Chat = { messages: ChatMsg[]; unread: number; last_read: string };

const word = (n: number, one: string, many = `${one}s`) => (n === 1 ? one : many);
const plural = (n: number, one: string, many = `${one}s`) => `${fmtNum(n)} ${word(n, one, many)}`;

export default function AdminDashboard() {
  const sum = useApi<Summary>(`${API}.summary`, {}, 120000);
  const [day, setDay] = useState(todayISO());
  const drv = useApi<Drivers>(`${API}.deliveries_by_driver`, { day }, 120000);
  const [chatUnread, setChatUnread] = useState<number | null>(null);
  const s = sum.data;
  const rules = s?.rules ?? { short_stock_kg: 600, purchase_late_days: 7, bobbin_return_days: 10 };

  const go = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
  const outOfStock = s?.short_stock.filter((r) => r.stock <= 0).length ?? 0;
  const requests = s?.pending_orders.filter((o) => o.approval === "New").length ?? 0;
  const bobbinPcs = s?.bobbins.reduce((t, b) => t + b.pcs, 0) ?? 0;
  const latePending = s?.late_purchase.reduce((t, p) => t + p.pending, 0) ?? 0;
  const unread = chatUnread ?? s?.chat_unread ?? 0;
  const isToday = day === todayISO();

  const tiles: { id: string; label: string; value?: number; hint: string; tone?: "bad" | "warn" }[] = [
    {
      id: "ad-stock", label: "Short stock", value: s?.short_stock.length,
      hint: `${word(s?.short_stock.length ?? 0, "colour")} under ${fmtNum(rules.short_stock_kg)} kg${outOfStock ? ` · ${outOfStock} out of stock` : ""}`,
      tone: s?.short_stock.length ? "bad" : undefined,
    },
    {
      id: "ad-orders", label: "Pending confirmation", value: s?.pending_orders.length,
      hint: `${word(s?.pending_orders.length ?? 0, "order")}${requests ? ` · ${requests} from customers` : ""}`,
      tone: s?.pending_orders.length ? "warn" : undefined,
    },
    {
      id: "ad-bobbins", label: "Bobbins not back", value: s?.bobbins.length,
      hint: `${word(s?.bobbins.length ?? 0, "party", "parties")} · ${plural(bobbinPcs, "bobbin")}, ${rules.bobbin_return_days}+ days`,
      tone: s?.bobbins.length ? "warn" : undefined,
    },
    {
      id: "ad-drivers", label: isToday ? "Deliveries today" : `Deliveries ${fmtDate(day)}`, value: drv.data?.challans,
      hint: `${word(drv.data?.challans ?? 0, "challan")} · ${plural(drv.data?.drivers.filter((g) => g.driver).length ?? 0, "driver")} · ${fmtKg(drv.data?.weight)}`,
    },
    {
      id: "ad-purchase", label: "Purchase not come", value: s?.late_purchase.length,
      hint: `${word(s?.late_purchase.length ?? 0, "PO")} · ${fmtKg(latePending)} after ${rules.purchase_late_days} days`,
      tone: s?.late_purchase.length ? "bad" : undefined,
    },
    { id: "ad-chat", label: "Office chat", value: unread, hint: "unread", tone: unread ? "warn" : undefined },
  ];

  return (
    <div className="mm-ad mm-page-enter">
      <header className="mm-app-header mm-ad-head">
        <div>
          <h1 className="mm-page-title">Admin Dashboard</h1>
          <p className="mm-page-sub">
            {new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long", year: "numeric" })}
          </p>
        </div>
        <button type="button" className="mm-btn-secondary mm-btn-compact" onClick={refreshAll} disabled={sum.loading}>
          <RefreshCw size={14} className={sum.loading ? "mm-ad-spin" : undefined} /> Refresh
        </button>
      </header>

      <div className="mm-ad-tiles">
        {tiles.map((t) => (
          <button key={t.id} type="button" className="mm-ad-tile" onClick={() => go(t.id)}>
            <span className="mm-ad-tile-label">
              {t.tone && <span className={`mm-ad-dot mm-ad-dot-${t.tone}`} aria-hidden />}
              {t.label}
            </span>
            <span className="mm-ad-tile-value">{t.value === undefined ? "—" : fmtNum(t.value)}</span>
            <span className="mm-ad-tile-hint">{t.hint}</span>
          </button>
        ))}
      </div>

      <div className="mm-ad-grid">
        <Panel
          id="ad-stock" icon={<PackageX size={17} />} title="Short stock"
          rule={`Colours with less than ${fmtNum(rules.short_stock_kg)} kg in stock (rolls and finished, all locations), lowest first`}
          count={s?.short_stock.length} link={{ to: "/inventory", label: "Inventory" }}
        >
          <Loaded state={sum}>{(d) => <ShortStock rows={d.short_stock} limit={d.rules.short_stock_kg} />}</Loaded>
        </Panel>

        <Panel
          id="ad-orders" icon={<ClipboardCheck size={17} />} title="Pending confirmation"
          rule="Orders not approved yet: customer requests, drafts, and orders sent back"
          count={s?.pending_orders.length} link={{ to: "/admin?tab=approvals", label: "Approve in Today" }}
        >
          <Loaded state={sum}>{(d) => <PendingOrders rows={d.pending_orders} />}</Loaded>
        </Panel>

        <Panel
          id="ad-bobbins" icon={<Disc3 size={17} />} title="Bobbins to pick up"
          rule={`Delivered ${rules.bobbin_return_days} or more days ago and the bobbins have not come back`}
          count={s?.bobbins.length} link={{ to: "/bobbin-report", label: "Bobbin Report" }}
        >
          <Loaded state={sum}>{(d) => <Bobbins rows={d.bobbins} />}</Loaded>
        </Panel>

        <Panel
          id="ad-drivers" icon={<Truck size={17} />} title="Deliveries with drivers"
          rule="Sales challans of the day, by who takes them out (Delivery by)"
          count={drv.data?.challans} link={{ to: "/challan-report", label: "Sales Challan Report" }}
          tools={
            <div className="mm-ad-daypick">
              <input type="date" className="mm-input mm-input-compact" value={day} aria-label="Day"
                onChange={(e) => setDay(e.target.value || todayISO())} />
              {!isToday && (
                <button type="button" className="mm-btn-secondary mm-btn-compact" onClick={() => setDay(todayISO())}>Today</button>
              )}
            </div>
          }
        >
          <Loaded state={drv}>{(d) => <DriverGroups data={d} />}</Loaded>
        </Panel>

        <Panel
          id="ad-purchase" icon={<Clock size={17} />} title="Purchase orders not come"
          rule={`Still pending ${rules.purchase_late_days} or more days after the order was placed`}
          count={s?.late_purchase.length} link={{ to: "/admin?tab=purchase", label: "Purchase pending" }}
        >
          <Loaded state={sum}>{(d) => <LatePurchase rows={d.late_purchase} />}</Loaded>
        </Panel>

        <Panel id="ad-chat" icon={<MessageSquare size={17} />} title="Office chat" rule="Everyone in the office sees this chat" count={unread || undefined}>
          <OfficeChat onUnread={setChatUnread} />
        </Panel>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------- shell

function Panel({ id, icon, title, rule, count, link, tools, children }: {
  id: string; icon: ReactNode; title: string; rule?: string; count?: number;
  link?: { to: string; label: string }; tools?: ReactNode; children: ReactNode;
}) {
  return (
    <section id={id} className="mm-ad-panel" aria-labelledby={`${id}-h`}>
      <header className="mm-ad-panel-head">
        <span className="mm-ad-panel-icon" aria-hidden>{icon}</span>
        <div className="mm-ad-panel-title">
          <h2 id={`${id}-h`}>{title}</h2>
          {rule && <p>{rule}</p>}
        </div>
        {count !== undefined && <span className="mm-ad-count">{fmtNum(count)}</span>}
      </header>
      {tools && <div className="mm-ad-tools">{tools}</div>}
      <div className="mm-ad-panel-body">{children}</div>
      {link && (
        <footer className="mm-ad-panel-foot">
          <Link to={link.to}>{link.label} <ArrowRight size={14} /></Link>
        </footer>
      )}
    </section>
  );
}

function Loaded<T>({ state, children }: { state: ApiState<T>; children: (d: T) => ReactNode }) {
  if (state.data) return <>{children(state.data)}</>;
  if (state.error) {
    return (
      <div className="mm-ad-empty">
        {state.error.message}{" "}
        <button type="button" className="mm-btn-secondary mm-btn-compact" onClick={state.reload}>Retry</button>
      </div>
    );
  }
  return <div className="mm-ad-empty">Loading…</div>;
}

const Empty = ({ children }: { children: ReactNode }) => <div className="mm-ad-empty">{children}</div>;

// ------------------------------------------------------------------------- 1. short stock

function ShortStock({ rows, limit }: { rows: StockRow[]; limit: number }) {
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return s ? rows.filter((r) => r.colour.toLowerCase().includes(s)) : rows;
  }, [rows, q]);
  if (!rows.length) return <Empty>Every colour has {fmtNum(limit)} kg or more.</Empty>;
  return (
    <>
      <input className="mm-input mm-input-compact mm-ad-find" placeholder="Find a colour" value={q}
        onChange={(e) => setQ(e.target.value)} aria-label="Find a colour" />
      {shown.length === 0 ? <Empty>No colour matches “{q}”.</Empty> : (
        <div className="mm-ad-list">
          {shown.map((r) => (
            <Link key={r.colour} to={`/stock-ledger?color=${encodeURIComponent(r.colour)}`} className="mm-ad-row">
              <div className="mm-ad-row-main">
                <span className="mm-ad-strong">{r.colour}</span>
                <span className="mm-ad-sub">
                  {r.stock <= 0 ? "Out of stock" : `Rolls ${fmtKg(r.rolls)} · finished ${fmtKg(r.finished)}`}
                  {r.on_order > 0 ? ` · ${fmtKg(r.on_order)} due from supplier` : ""}
                </span>
              </div>
              <div className="mm-ad-row-side">
                <span className={`mm-ad-figure ${r.stock <= 0 ? "mm-ad-bad" : ""}`}>{fmtKg(r.stock)}</span>
                <span className="mm-ad-meter" aria-hidden>
                  <span style={{ width: `${Math.min(100, (r.stock / limit) * 100)}%` }} />
                </span>
              </div>
            </Link>
          ))}
        </div>
      )}
    </>
  );
}

// ------------------------------------------------------------------------- 2. pending confirmation

const APPROVAL: Record<string, { label: string; tone: string }> = {
  New: { label: "Customer request", tone: "accent" },
  Pending: { label: "Draft", tone: "info" },
  Rejected: { label: "Sent back", tone: "bad" },
};

function PendingOrders({ rows }: { rows: PendingOrder[] }) {
  if (!rows.length) return <Empty>No order is waiting for confirmation.</Empty>;
  return (
    <div className="mm-ad-list">
      {rows.map((o) => {
        const a = APPROVAL[o.approval] ?? { label: o.approval, tone: "info" };
        return (
          <Link key={o.name} to={`/sales-order?order=${encodeURIComponent(o.name)}`} className="mm-ad-row">
            <div className="mm-ad-row-main">
              <span className="mm-ad-strong">#{o.name} · {o.party_name}</span>
              <span className="mm-ad-sub">{o.colours || "—"}</span>
              <span className="mm-ad-sub">
                {fmtDate(o.transaction_date)} · {o.days === 0 ? "today" : `${plural(o.days, "day")} waiting`}
                {o.placed_via ? ` · via ${o.placed_via}` : ""}
              </span>
            </div>
            <div className="mm-ad-row-side">
              <span className="mm-ad-figure">{fmtKg(o.ordered_weight)}</span>
              <span className="mm-ad-pills">
                {o.urgent && <span className="mm-ad-pill mm-ad-pill-bad"><Flame size={11} /> Urgent</span>}
                <span className={`mm-ad-pill mm-ad-pill-${a.tone}`}>{a.label}</span>
              </span>
            </div>
          </Link>
        );
      })}
    </div>
  );
}

// ------------------------------------------------------------------------- 3. bobbins

function Bobbins({ rows }: { rows: BobbinRow[] }) {
  if (!rows.length) return <Empty>No bobbins are out past the return time.</Empty>;
  const today = todayISO();
  return (
    <div className="mm-ad-list">
      {rows.map((b) => (
        <Link key={b.party} className="mm-ad-row"
          to={`/bobbin-report?party=${encodeURIComponent(b.party)}&from=${b.oldest}&to=${today}`}>
          <div className="mm-ad-row-main">
            <span className="mm-ad-strong">{b.party_name}</span>
            <span className="mm-ad-sub">
              Out since {fmtDate(b.oldest)} · {b.challans.join(", ")}{b.more_challans ? ` +${b.more_challans} more` : ""}
            </span>
            {b.bobbins.length > 1 && (
              <span className="mm-ad-sub">
                {b.bobbins.slice(0, 3).map((x) => `${x.bobbin} ${fmtNum(x.pcs)}`).join(" · ")}
                {b.bobbins.length > 3 ? " …" : ""}
              </span>
            )}
          </div>
          <div className="mm-ad-row-side">
            <span className="mm-ad-figure">{plural(b.pcs, "bobbin")}</span>
            {b.box > 0 && <span className="mm-ad-sub">{plural(b.box, "box", "boxes")}</span>}
            <span className={`mm-ad-pill ${b.days >= 30 ? "mm-ad-pill-bad" : "mm-ad-pill-warn"}`}>{b.days} days</span>
          </div>
        </Link>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------------- 4. drivers

function DriverGroups({ data }: { data: Drivers }) {
  if (!data.drivers.length) return <Empty>No sales challan on {fmtDate(data.day)}.</Empty>;
  return (
    <div className="mm-ad-groups">
      {data.drivers.map((g) => (
        <div key={g.driver || "-"} className="mm-ad-group">
          <div className="mm-ad-group-head">
            <Truck size={15} aria-hidden />
            <span className={g.driver ? "mm-ad-strong" : "mm-ad-strong mm-ad-none"}>{g.driver || "No driver entered"}</span>
            <span className="mm-ad-sub">
              {plural(g.challans.length, "challan")} · {plural(g.parties, "party", "parties")} · {fmtKg(g.weight)}
              {g.box ? ` · ${plural(g.box, "box", "boxes")}` : ""}
            </span>
          </div>
          {g.challans.map((c) => (
            <Link key={c.name} to={`/challan-report?challan=${encodeURIComponent(c.name)}`} className="mm-ad-row mm-ad-row-sub">
              <div className="mm-ad-row-main">
                <span className="mm-ad-strong">{c.challan_no} · {c.party_name}</span>
                <span className="mm-ad-sub">
                  {c.colours || "—"}{c.orders ? ` · order ${c.orders}` : ""}{c.vehicle_no ? ` · ${c.vehicle_no}` : ""}
                </span>
              </div>
              <div className="mm-ad-row-side">
                <span className="mm-ad-figure">{fmtKg(c.weight)}</span>
                {c.box > 0 && <span className="mm-ad-sub">{plural(c.box, "box", "boxes")}</span>}
              </div>
            </Link>
          ))}
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------------- 5. purchase

function LatePurchase({ rows }: { rows: LatePo[] }) {
  if (!rows.length) return <Empty>Every purchase order placed a week ago or earlier has come.</Empty>;
  return (
    <div className="mm-ad-list">
      {rows.map((p) => (
        <Link key={p.name} to={`/purchase-order/${encodeURIComponent(p.name)}`} className="mm-ad-row">
          <div className="mm-ad-row-main">
            <span className="mm-ad-strong">{p.supplier ? `${p.supplier} · ` : ""}PO {p.order_no}</span>
            <span className="mm-ad-sub">
              {p.color || "—"}{p.sales_order ? ` · for order #${p.sales_order}` : ""}
            </span>
            <span className="mm-ad-sub">
              Ordered {fmtDate(p.order_date)}{p.delivery_date ? ` · due ${fmtDate(p.delivery_date)}` : ""}
              {p.received > 0 ? ` · ${fmtKg(p.received)} of ${fmtKg(p.qty_kg)} came` : ""}
            </span>
          </div>
          <div className="mm-ad-row-side">
            <span className="mm-ad-figure">{fmtKg(p.pending)}</span>
            <span className="mm-ad-pills">
              {p.urgent && <span className="mm-ad-pill mm-ad-pill-bad"><Flame size={11} /> Urgent</span>}
              <span className={`mm-ad-pill ${p.days >= 14 ? "mm-ad-pill-bad" : "mm-ad-pill-warn"}`}>{p.days} days</span>
            </span>
          </div>
        </Link>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------------- 6. chat

function dayLabel(at: string) {
  const d = at.slice(0, 10);
  if (d === todayISO()) return "Today";
  if (d === todayISO(-1)) return "Yesterday";
  return fmtDate(d);
}
const timeOf = (at: string) => {
  const t = new Date(at.replace(" ", "T"));
  return Number.isNaN(t.getTime()) ? "" : t.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
};

function OfficeChat({ onUnread }: { onUnread: (n: number) => void }) {
  const st = useApi<Chat>(`${API}.chat`, {}, 10000);
  const [sent, setSent] = useState<ChatMsg[]>([]);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [readMark, setReadMark] = useState<string | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const [visible, setVisible] = useState(false);

  // Where "new" starts is fixed at the first load, so the line stays put while reading.
  useEffect(() => {
    if (st.data && readMark === null) setReadMark(st.data.last_read);
  }, [st.data, readMark]);

  const messages = useMemo(() => {
    const byName = new Map<string, ChatMsg>();
    for (const m of st.data?.messages ?? []) byName.set(m.name, m);
    for (const m of sent) if (!byName.has(m.name)) byName.set(m.name, m);
    return [...byName.values()].sort((a, b) => a.at.localeCompare(b.at));
  }, [st.data, sent]);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => setVisible(e.isIntersecting), { threshold: 0.25 });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  // Read once it is on screen; until then the dashboard shows the unread count.
  const unread = st.data?.unread ?? 0;
  useEffect(() => {
    if (!st.data) return;
    if (!visible || !unread || document.visibilityState !== "visible") {
      onUnread(unread);
      return;
    }
    onUnread(0);
    call(`${API}.mark_chat_read`, {}, { post: true }).catch(() => undefined);
  }, [st.data, unread, visible, onUnread]);

  useEffect(() => {
    const el = listRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [messages.length]);

  async function send() {
    const msg = text.trim();
    if (!msg || sending) return;
    setSending(true);
    try {
      const m = await call<ChatMsg>(`${API}.send_chat`, { message: msg }, { post: true });
      setSent((s) => [...s, m]);
      setText("");
      stick.current = true;
      st.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setSending(false);
    }
  }

  let lastDay = "";
  let lastSender = "";
  let newShown = false;
  return (
    <div className="mm-ad-chat" ref={boxRef}>
      <div
        className="mm-ad-chat-list"
        ref={listRef}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        }}
        aria-live="polite"
      >
        {!st.data && !st.error && <Empty>Loading…</Empty>}
        {st.error && !st.data && <Empty>{st.error.message}</Empty>}
        {st.data && messages.length === 0 && <Empty>No messages yet.</Empty>}
        {messages.map((m) => {
          const d = dayLabel(m.at);
          const showDay = d !== lastDay;
          const showNew = !newShown && !!readMark && !m.mine && m.at > readMark;
          if (showNew) newShown = true;
          const showName = !m.mine && (m.sender !== lastSender || showDay || showNew);
          lastDay = d;
          lastSender = m.sender;
          return (
            <div key={m.name}>
              {showDay && <div className="mm-ad-chat-day">{d}</div>}
              {showNew && <div className="mm-ad-chat-new">New</div>}
              <div className={`mm-ad-msg ${m.mine ? "mm-ad-msg-mine" : ""}`}>
                {showName && <span className="mm-ad-msg-name">{m.sender_name}</span>}
                <span className="mm-ad-msg-text">{m.message}</span>
                <span className="mm-ad-msg-time">{timeOf(m.at)}</span>
              </div>
            </div>
          );
        })}
      </div>
      <div className="mm-ad-chat-compose">
        <textarea
          className="mm-input"
          rows={1}
          placeholder="Message the office"
          value={text}
          maxLength={2000}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send();
            }
          }}
          aria-label="Message"
        />
        <button type="button" className="mm-btn-primary mm-btn-glow" disabled={!text.trim() || sending} onClick={() => void send()}
          aria-label="Send">
          <Send size={16} />
        </button>
      </div>
    </div>
  );
}
