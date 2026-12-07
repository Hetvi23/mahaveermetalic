# Copyright (c) 2026, Mahaveer and contributors
# License: MIT
"""Admin Dashboard (Hetvi's note of 4 Dec 2026, "Admin Dashboard"):

1. Short stock (< 600)
2. Pending confirmation (orders)
3. Schedule of bobbin (not picked up): the order was delivered, 10 days have gone by,
   and the bobbins have not come back
4. Delivery planned with drivers
5. Purchase orders pending that have not come after 7 days
6. Chat option (internal)

Nothing is re-derived here. Stock is MM Roll Inventory as the Inventory screen reads it,
orders and purchases come through the same helpers as the "Today" screen, and bobbins
through the bobbin ledger. So a figure on the dashboard always matches the screen it
links to.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, now_datetime, nowdate

from mahaveermetalic.mahaveer_metallic.app_access import require_staff
from mahaveermetalic.mahaveer_metallic.api import portal

#: The note's three numbers.
SHORT_STOCK_KG = 600
PURCHASE_LATE_DAYS = 7
BOBBIN_RETURN_DAYS = 10

CHAT_READ_KEY = "mm_chat_last_read"
CHAT_PAGE = 60
CHAT_MAX_LEN = 2000


@frappe.whitelist()
def summary():
	require_staff()
	purchase = [r for r in portal._purchase_rows() if not r["done"]]
	return {
		"rules": {
			"short_stock_kg": SHORT_STOCK_KG,
			"purchase_late_days": PURCHASE_LATE_DAYS,
			"bobbin_return_days": BOBBIN_RETURN_DAYS,
		},
		"short_stock": _short_stock(purchase),
		"pending_orders": _pending_orders(),
		"bobbins": _bobbins_not_back(),
		"late_purchase": _late_purchase(purchase),
		"chat_unread": _chat_unread(),
	}


# --------------------------------------------------------------------------- 1. short stock

def _short_stock(purchase):
	"""Colours ever held in stock whose stock now is under 600 kg, lowest first.

	Stock = what is available on MM Roll Inventory (stock − reserved − issued), rolls and
	finished boxes together, summed over every location. That is the figure the order
	screen checks a new order against. What is still due from suppliers is shown beside it,
	so a colour already on order is not ordered twice.
	"""
	rows = frappe.db.sql(
		"""
		select trim(color_name) as colour,
			sum(ifnull(stock_weight, 0) - ifnull(reserved_weight, 0) - ifnull(issued_weight, 0)) as stock,
			sum(case when trim(ifnull(roll_no, '')) = trim(color_name)
				then ifnull(stock_weight, 0) - ifnull(reserved_weight, 0) - ifnull(issued_weight, 0)
				else 0 end) as finished,
			max(modified) as last_moved
		from `tabMM Roll Inventory`
		where ifnull(trim(color_name), '') != ''
		group by trim(color_name)
		having stock < %(limit)s
		order by stock asc, colour asc
		""",
		{"limit": SHORT_STOCK_KG},
		as_dict=True,
	)
	on_order = {}
	for p in purchase:
		key = portal._norm(p["color"])
		on_order[key] = on_order.get(key, 0.0) + flt(p["pending"])
	out = []
	for r in rows:
		stock = max(0.0, round(flt(r.stock), 3))
		finished = max(0.0, round(flt(r.finished), 3))
		out.append({
			"colour": r.colour,
			"stock": stock,
			"rolls": max(0.0, round(stock - finished, 3)),
			"finished": finished,
			"on_order": round(on_order.get(portal._norm(r.colour), 0.0), 3),
			"last_moved": str(getdate(r.last_moved)) if r.last_moved else None,
		})
	return out


# --------------------------------------------------------------------------- 2. pending confirmation

def _pending_orders():
	"""Orders not yet confirmed: customer requests, drafts, and drafts sent back. The same
	list as Today › Approvals."""
	out = []
	today = getdate(nowdate())
	for o in portal.admin_approvals()["orders"]:
		out.append({
			"name": o["name"],
			"party_name": o["party_name"],
			"colours": o["colours"],
			"ordered_weight": flt(o["ordered_weight"], 3),
			"ordered_box": flt(o["ordered_box"], 3),
			"transaction_date": o["transaction_date"],
			"delivery_date": o["delivery_date"],
			"approval": o["approval"],
			"placed_via": o["placed_via"],
			"urgent": o["urgent"],
			"days": (today - getdate(o["transaction_date"])).days if o["transaction_date"] else 0,
		})
	return out


# --------------------------------------------------------------------------- 3. bobbins not back

def _bobbins_not_back():
	"""Parties holding our bobbins (or boxes) that went out 10 or more days ago.

	The ledger does not tie a return to the challan it answers, so returns are matched to
	the oldest bobbins out first, per party. Whatever is left unmatched and is 10+ days old
	is still to be picked up. A party's own bobbins (Bobbin Master owner = that party) are
	theirs to keep and never counted.

	Matched across all bobbin types, not per type: challans send bobbins out under one type
	(often the plain "MM") and the return gets booked under another ("MM SMALL 12000 MTR"),
	so per type a party that brought back more than it took still showed thousands out.
	Pooled, the total still out is the party's closing on the Bobbin Report.
	"""
	cutoff = getdate(add_days(nowdate(), -BOBBIN_RETURN_DAYS))
	today = getdate(nowdate())
	entries = frappe.db.sql(
		"""
		select l.party, l.bobbin, l.posting_date, l.voucher_type, l.voucher_no,
			ifnull(l.out_qty, 0) as out_qty, ifnull(l.in_qty, 0) as in_qty,
			ifnull(l.box_out, 0) as box_out, ifnull(l.box_in, 0) as box_in
		from `tabMM Bobbin Ledger Entry` l
		left join `tabMM Bobbin Master` b on b.name = l.bobbin
		where ifnull(l.party, '') != ''
			and not (ifnull(b.owner_type, 'MM') = 'Party' and ifnull(b.party, '') = l.party)
		order by l.posting_date asc, l.creation asc
		""",
		as_dict=True,
	)
	books = {}
	for e in entries:
		b = books.setdefault(e.party, {"outs": [], "box_outs": [], "in": 0.0, "box_in": 0.0})
		if flt(e.out_qty) > 0:
			b["outs"].append([getdate(e.posting_date), flt(e.out_qty), e])
		if flt(e.box_out) > 0:
			b["box_outs"].append([getdate(e.posting_date), flt(e.box_out), e])
		b["in"] += flt(e.in_qty)
		b["box_in"] += flt(e.box_in)

	def still_out(outs, returned):
		left = []
		for day, qty, e in outs:
			used = min(qty, returned)
			returned -= used
			if qty - used > 1e-9:
				left.append((day, qty - used, e))
		return left

	parties = {}
	for party, b in books.items():
		pcs = still_out(b["outs"], b["in"])
		boxes = still_out(b["box_outs"], b["box_in"])
		late_pcs = [x for x in pcs if x[0] <= cutoff]
		late_box = [x for x in boxes if x[0] <= cutoff]
		if not late_pcs and not late_box:
			continue
		p = {"party": party, "pcs": sum(x[1] for x in late_pcs), "box": sum(x[1] for x in late_box),
			"all_pcs": sum(x[1] for x in pcs), "oldest": None, "vouchers": {}}
		# What is still out, by the bobbin type it went out as.
		kinds = {}
		for day, qty, e in late_pcs:
			kinds.setdefault(e.bobbin or "", [0.0, 0.0])[0] += qty
		for day, qty, e in late_box:
			kinds.setdefault(e.bobbin or "", [0.0, 0.0])[1] += qty
		p["bobbins"] = [{"bobbin": k or "—", "pcs": round(v[0], 3), "box": round(v[1], 3)}
			for k, v in kinds.items()]
		for day, qty, e in late_pcs + late_box:
			p["oldest"] = day if not p["oldest"] or day < p["oldest"] else p["oldest"]
			p["vouchers"].setdefault((e.voucher_type, e.voucher_no), day)
		parties[party] = p

	# Show the challan number a person would recognise, not the internal ID: a challan's own
	# number, the paper number on a Bobbin In / Out entry (its ID is a hash), or "Opening".
	vouchers = {k for p in parties.values() for k in p["vouchers"]}
	label = {}
	challan_ids = [vno for vt, vno in vouchers if vt in ("Sales Challan", "Job In")]
	if challan_ids:
		for r in frappe.get_all("MM Sales Challan", filters={"name": ["in", challan_ids]},
				fields=["name", "challan_no"], limit_page_length=0):
			label[r.name] = r.challan_no or r.name
	tracking_ids = [vno for vt, vno in vouchers if vt == "Bobbin Challan"]
	if tracking_ids:
		for r in frappe.get_all("MM Bobbin Box Tracking", filters={"name": ["in", tracking_ids]},
				fields=["name", "challan_number"], limit_page_length=0):
			label[r.name] = r.challan_number or _("Bobbin out")
	names = portal._party_names(parties.keys())
	out = []
	for p in parties.values():
		oldest_first = sorted(p["vouchers"].items(), key=lambda kv: kv[1])
		out.append({
			"party": p["party"],
			"party_name": names.get(p["party"], p["party"]),
			"pcs": round(p["pcs"], 3),
			"box": round(p["box"], 3),
			"all_pcs": round(p["all_pcs"], 3),
			"oldest": str(p["oldest"]),
			"days": (today - p["oldest"]).days,
			"bobbins": sorted(p["bobbins"], key=lambda x: -x["pcs"]),
			"challans": [
				_("Opening") if vt == "Opening" else label.get(vno, vno)
				for (vt, vno), _day in oldest_first[:3]
			],
			"more_challans": max(0, len(oldest_first) - 3),
		})
	out.sort(key=lambda r: (r["oldest"], -r["pcs"]))
	return out


# --------------------------------------------------------------------------- 4. deliveries by driver

@frappe.whitelist()
def deliveries_by_driver(day=None):
	"""The day's sales challans grouped by who takes them out ("Delivery by" on the challan)."""
	require_staff()
	d = portal._date_or_none(day) or getdate(nowdate())
	challans = portal._challan_rows(["c.transaction_date = %(d)s"], {"d": d}, limit=500)
	by = {}
	if challans:
		by = {
			r.name: (r.delivery_by or "").strip()
			for r in frappe.get_all("MM Sales Challan", filters={"name": ["in", [c.name for c in challans]]},
				fields=["name", "delivery_by"], limit_page_length=0)
		}
	groups = {}
	for c in challans:
		driver = by.get(c.name, "")
		key = driver.lower()
		g = groups.setdefault(key, {"driver": driver, "challans": [], "weight": 0.0, "box": 0.0, "parties": set()})
		g["challans"].append({
			"name": c.name,
			"challan_no": c.challan_no or c.name,
			"party_name": c.party_name,
			"company_name": c.company_name,
			"weight": flt(c.total_weight, 3),
			"box": flt(c.total_box, 3),
			"orders": c.orders,
			"vehicle_no": c.vehicle_no,
			"colours": ", ".join(l["color"] for l in c.lines),
		})
		g["weight"] += flt(c.total_weight)
		g["box"] += flt(c.total_box)
		g["parties"].add(c.party)
	out = []
	for key, g in groups.items():
		out.append({
			"driver": g["driver"],
			"challans": g["challans"],
			"weight": round(g["weight"], 3),
			"box": round(g["box"], 3),
			"parties": len(g["parties"]),
		})
	# Named drivers first, most weight first; the challans nobody was named for, last.
	out.sort(key=lambda g: (not g["driver"], -g["weight"], g["driver"].lower()))
	return {
		"day": str(d),
		"drivers": out,
		"challans": len(challans),
		"weight": round(sum(flt(c.total_weight) for c in challans), 3),
	}


# --------------------------------------------------------------------------- 5. late purchase

def _late_purchase(purchase):
	"""Purchase orders still not (fully) received 7 or more days after they were placed."""
	today = getdate(nowdate())
	out = []
	for r in purchase:
		if not r["order_date"]:
			continue
		days = (today - getdate(r["order_date"])).days
		if days < PURCHASE_LATE_DAYS:
			continue
		out.append({
			"name": r["name"],
			"order_no": r["order_no"],
			"supplier": r["supplier"],
			"color": r["color"],
			"sales_order": r["sales_order"],
			"qty_kg": r["qty_kg"],
			"received": r["received"],
			"pending": r["pending"],
			"order_date": str(r["order_date"]),
			"delivery_date": str(r["delivery_date"]) if r["delivery_date"] else None,
			"days": days,
			"urgent": r["urgent"],
		})
	out.sort(key=lambda r: (not r["urgent"], -r["days"], r["name"]))
	return out


# --------------------------------------------------------------------------- 6. office chat

def _last_read(user=None):
	return frappe.defaults.get_user_default(CHAT_READ_KEY, user or frappe.session.user) or "2000-01-01 00:00:00"


def _chat_unread(user=None):
	user = user or frappe.session.user
	return cint(frappe.db.sql(
		"select count(*) from `tabMM Chat Message` where creation > %s and owner != %s",
		(_last_read(user), user),
	)[0][0])


def _chat_rows(rows):
	users = {r.owner for r in rows}
	full = {}
	if users:
		full = {u.name: (u.full_name or u.name) for u in frappe.get_all(
			"User", filters={"name": ["in", list(users)]}, fields=["name", "full_name"])}
	me = frappe.session.user
	return [
		{
			"name": r.name,
			"message": r.message,
			"sender": r.owner,
			"sender_name": full.get(r.owner, r.owner),
			"at": str(r.creation),
			"mine": r.owner == me,
		}
		for r in rows
	]


@frappe.whitelist()
def chat(after=None):
	"""The office chat: the latest messages, or only those after `after` (a timestamp the
	page already has). Oldest first."""
	require_staff()
	if after:
		rows = frappe.get_all("MM Chat Message", filters={"creation": [">", after]},
			fields=["name", "message", "owner", "creation"], order_by="creation asc", limit_page_length=CHAT_PAGE)
	else:
		rows = frappe.get_all("MM Chat Message", fields=["name", "message", "owner", "creation"],
			order_by="creation desc", limit_page_length=CHAT_PAGE)
		rows.reverse()
	return {"messages": _chat_rows(rows), "unread": _chat_unread(), "last_read": _last_read()}


@frappe.whitelist(methods=["POST"])
def send_chat(message):
	require_staff()
	text = (message or "").strip()
	if not text:
		frappe.throw(_("Type a message first."))
	if len(text) > CHAT_MAX_LEN:
		frappe.throw(_("Keep a message under {0} characters.").format(CHAT_MAX_LEN))
	doc = frappe.get_doc({"doctype": "MM Chat Message", "message": text})
	doc.insert(ignore_permissions=True)
	_mark_read(doc.creation)
	return _chat_rows([frappe._dict(name=doc.name, message=doc.message, owner=doc.owner, creation=doc.creation)])[0]


@frappe.whitelist(methods=["POST"])
def mark_chat_read():
	require_staff()
	_mark_read(now_datetime())
	return {"unread": 0}


def _mark_read(at):
	frappe.defaults.set_user_default(CHAT_READ_KEY, str(at), frappe.session.user)
