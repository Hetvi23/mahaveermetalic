# Copyright (c) 2026, Mahaveer and contributors
# License: MIT
"""Inward posting helpers."""

import json
import re

import frappe
from frappe import _
from mahaveermetalic.mahaveer_metallic.app_access import require_admin

from mahaveermetalic.mahaveer_metallic.doctype.mm_settings.mm_settings import (
	get_inward_over_tolerance,
)


# A little slack when comparing entered weight to the challan's expected weight, so
# floating-point noise / minor rounding on the scale doesn't trip the over-receipt guard.
# The PERCENTAGE allowance is configurable (MM Settings) because how much extra a shop
# will accept is a business call, not a constant: it is 20% here, where it used to be a
# hardcoded 2%.
_RECEIPT_TOLERANCE = 0.5  # kg absolute floor, for scale rounding


def _challan_expected_from_vm(challan_no: str) -> dict:
	"""Verify a challan against Veermetlon and return its expected totals.

	This IS the verification: `veermetlon.fetch_challan` throws if the challan isn't in
	Veermetlon, so a made-up challan number can never be received.
	"""
	from mahaveermetalic.mahaveer_metallic.api import veermetlon

	vm = veermetlon.fetch_challan(challan_no)
	items = vm.get("items") or []
	return {
		"expected_weight": round(sum(float(it.get("weight") or 0) for it in items), 3),
		"expected_box": round(sum(float(it.get("qty") or 0) for it in items), 3),
		"expected_rolls": len(items),
		"items": items,
		"matching_orders": vm.get("matching_orders") or [],
		"coating": vm.get("coating"),
		"sales_order": vm.get("sales_order"),
	}


# A challan belongs to the ROW it was entered on, so what has been received against it is
# a sum over inward ITEMS, not over inward headers: one inward can receive several
# challans and its header can only name one of them. An item that names no challan falls
# back to its parent's header challan — that is exactly what every inward posted before
# the challan moved onto the row looks like, so both read the same way here.
_CHALLAN_OF_ITEM = "coalesce(nullif(ii.challan_number, ''), i.challan_number)"

# A challan number is the SUPPLIER'S OWN serial, not ours — every supplier numbers from 1,
# so "123" from NKL Metlon and "123" from Veermetlon are two different documents. Matching
# on the number alone made one supplier's challan close another's, and the second delivery
# was refused as "already fully received".
#
# The pair (supplier, number) is the identity. A row with NO supplier on file cannot be
# told apart from anything, so it still matches on the number alone — that keeps the guard
# exactly as strong as it was on every inward posted before Supplier was filled in, and
# only relaxes it where we positively know the two challans came from different suppliers.
_SAME_SUPPLIER = (
	"(ifnull(ii.supplier, '') = '' or %(sup)s = '' or ii.supplier = %(sup)s)"
)

_ORDER_OF_ITEM = "coalesce(nullif(ii.customer_order, ''), i.sales_order)"

# …AND THE ORDER IT WAS RECEIVED AGAINST. One supplier's challan legitimately carries
# material for more than one of our orders, and it arrives separately: challan 123 for
# order 3 today, challan 123 for order 5 next week. Keyed on (supplier, number) alone the
# first receipt CLOSED the challan and the second was refused as "already fully received",
# so the only way to book it was to invent a challan number that does not exist on the
# supplier's paper.
#
# The identity is therefore (supplier, number, order). A row that names no order cannot be
# told apart from anything, so it still matches on the pair alone — the guard stays exactly
# as strong as it was wherever the order is unknown, and only relaxes where we positively
# know the two receipts are for different orders.
_SAME_ORDER = (
	f"(ifnull({_ORDER_OF_ITEM}, '') = '' or %(ord)s = '' or {_ORDER_OF_ITEM} = %(ord)s)"
)


def _prior_receipt(challan_no: str, exclude: str = None, supplier: str = None, order: str = None):
	"""What is already received on this challan, and whether it is closed.

	Tracks both weight and box received, so box-only challans (no weight target) can
	still be closed/capped on their box quantity."""
	rows = frappe.db.sql(
		f"""
		select i.name, i.receipt_status, ifnull(i.is_gr, 0) as is_gr,
			coalesce(sum(ii.weight), 0) as weight, coalesce(sum(ii.qty_box), 0) as box
		from `tabMM Inward` i
		join `tabMM Inward Item` ii on ii.parent = i.name
		where i.docstatus = 1 and i.name != %(me)s and {_CHALLAN_OF_ITEM} = %(ch)s
			and {_SAME_SUPPLIER} and {_SAME_ORDER}
		group by i.name, i.receipt_status, i.is_gr
		""",
		{"ch": challan_no, "me": exclude or "", "sup": (supplier or "").strip(),
			"ord": (order or "").strip()},
		as_dict=True,
	)
	return {
		"rows": rows,
		# A goods return's rows are negative, so they net themselves off the received figure —
		# material handed back is not material received.
		"received_weight": round(sum(float(r.weight or 0) for r in rows), 3),
		"received_box": round(sum(float(r.box or 0) for r in rows), 3),
		# …but a return never CLOSES a challan. Only a receipt can do that.
		"closed": any(not r.is_gr and (r.receipt_status or "Complete") == "Complete" for r in rows),
	}


def challan_closed_by(challan_no: str, exclude: str = None, supplier: str = None, order: str = None):
	"""The submitted inward that closed this challan, if one did.

	A challan is closed once an inward that received it was posted Complete; a Partial one
	leaves it open for the rest. Shared with MM Inward.validate so the screen's check and
	the document's guard cannot disagree about what "closed" means.

	Scoped to the supplier — see _SAME_SUPPLIER. Two suppliers may both send a challan 123
	and neither closes the other.
	"""
	hit = frappe.db.sql(
		f"""
		select i.name
		from `tabMM Inward` i
		join `tabMM Inward Item` ii on ii.parent = i.name
		where i.docstatus = 1 and ifnull(i.receipt_status, 'Complete') = 'Complete'
			and ifnull(i.is_gr, 0) = 0
			and i.name != %(me)s and {_CHALLAN_OF_ITEM} = %(ch)s
			and {_SAME_SUPPLIER} and {_SAME_ORDER}
		limit 1
		""",
		{"ch": challan_no, "me": exclude or "", "sup": (supplier or "").strip(),
			"ord": (order or "").strip()},
	)
	return hit[0][0] if hit else None


def _challan_lock_key(challan_no: str, supplier: str = None, order: str = None):
	"""The lock names the same thing the guards do — one supplier's challan for one order.
	Keyed more loosely it serializes receipts that cannot collide: on the number alone, two
	unrelated suppliers; on (supplier, number), the same challan being booked against two
	different orders."""
	return f"mm_inward_challan_{(supplier or '').strip()}_{(order or '').strip()}_{challan_no}"


def _acquire_challan_lock(challan_no: str, supplier: str = None, order: str = None):
	"""Serialize concurrent post_inward calls for the same challan with a MariaDB
	advisory lock, so two operators posting the same challan at once can't both pass the
	closed / over-receipt checks and double-post. Best-effort: reduces the TOCTOU window
	to the commit boundary."""
	got = frappe.db.sql("select get_lock(%s, 10)", (_challan_lock_key(challan_no, supplier, order),))
	if not (got and got[0][0]):
		frappe.throw(_("Another inward for challan {0} is being posted — please retry.").format(challan_no))


def _release_challan_lock(challan_no: str, supplier: str = None, order: str = None):
	try:
		frappe.db.sql("select release_lock(%s)", (_challan_lock_key(challan_no, supplier, order),))
	except Exception:
		pass


def _ensure_job_work_order(data, items):
	"""Raise the Sales Order behind a job-work inward, and point its rows at it.

	A job-work receipt is the party's OWN material coming in to be worked on. There is no
	order behind it — nobody sold anything — yet every stage downstream is keyed to one:
	a program needs an order, production is measured against one, and the challan back
	references it. Without this the operator had to remember to key an order by hand
	first, and a job-work inward keyed without one simply could not be programmed.

	One order per inward, carrying a line per colour/cut received. It is submitted on the
	spot: the material is physically here, so there is nothing for an admin to approve, and
	the inward about to be posted is refused against a draft order.

	The sale rate is left at zero deliberately — job work is priced later, and inventing a
	rate now would put a number nobody agreed into the books. `job_work_flag` is what tells
	every screen downstream what this is.
	"""
	job_rows = [i for i in items if frappe.utils.cint(i.get("job_work")) and not i.get("customer_order")]
	if not job_rows:
		return
	if not data.get("party"):
		frappe.throw(_("Job work is received against a party — choose one."))
	if not data.get("company_name"):
		frappe.throw(
			_("Job work is received company-wise. Choose the company this material belongs to "
			  "before posting it.")
		)

	# One line per colour + cut, so a lot split over several rolls is one order line.
	lines = {}
	for i in job_rows:
		key = (i.get("color_name") or "", (i.get("cut") or "").strip())
		e = lines.setdefault(key, {"color_name": key[0], "cut": key[1] or None,
			"qty_weight": 0.0, "qty_box": 0.0, "sale_rate": 0})
		e["qty_weight"] += frappe.utils.flt(i.get("weight") or 0)
		e["qty_box"] += frappe.utils.flt(i.get("qty_box") or 0)
	for e in lines.values():
		e["qty_weight"] = round(e["qty_weight"], 3)
		e["qty_box"] = round(e["qty_box"], 3)

	so = frappe.get_doc({
		"doctype": "MM Sales Order",
		"transaction_date": data.get("posting_date") or frappe.utils.today(),
		"party": data.get("party"),
		"company_name": data.get("company_name"),
		"branch": data.get("branch"),
		"location": data.get("location"),
		"job_work_flag": 1,
		"items": list(lines.values()),
	})
	so.insert(ignore_permissions=True)
	so.submit()

	for i in job_rows:
		i["customer_order"] = so.name
	return so.name


def _assign_lots(data):
	"""Resolve (and stamp) a lot PER ENTRY ROW.

	A lot is one row's worth of material: the operator keys the challan, supplier, order
	and colour once, then weighs any number of rolls under it — and every one of those
	rolls belongs to that one lot. The client tags each roll line with the row it was
	weighed on (`lot_group`), which is what makes the rolls of a row share a lot instead
	of taking one each.

	Separate rows are separate lots, same colour or not — the lots this document has already
	taken are passed to `resolve_lot` so a second row naming the same challan gets its own
	rather than joining the first.

	Rows arriving without that tag (desk entry, older API callers) fall back to grouping
	by colour + challan, which is the lot's own identity — so nothing that posted before
	changes shape.

	Sets `lot` (link) and `lot_number` (the LT display id) on every item, plus the first
	row's on the header, so the id flows into roll inventory, the stock ledger and
	everything downstream.
	"""
	from mahaveermetalic.mahaveer_metallic.doctype.mm_lot.mm_lot import resolve_lot

	header_challan = (data.get("challan_number") or "").strip()
	resolved, first = {}, None
	for item in data.get("items") or []:
		colour = item.get("color_name")
		if not colour:
			continue
		challan = (item.get("challan_number") or "").strip() or header_challan
		group = item.pop("lot_group", None)
		key = f"g:{group}" if group not in (None, "") else f"c:{colour}|{challan}"
		res = resolved.get(key)
		if res is None:
			try:
				res = resolve_lot(
					color=colour,
					challan_number=challan or None,
					posting_date=data.get("posting_date"),
					exclude=[r["lot"] for r in resolved.values()],
				)
			except Exception as e:
				frappe.log_error(title="lot resolve failed")
				frappe.throw(_("Could not allocate a lot for colour {0}: {1}").format(colour, str(e)))
			resolved[key] = res
		item["lot"] = res["lot"]
		item["lot_number"] = res["lot_id"]
		first = first or res
	# The header keeps the FIRST row's lot: it is what the list view, the older reports and
	# the roll-stock fallback read, and a single-row inward is still simply "its lot".
	if first:
		data["lot"] = first["lot"]
		data["lot_number"] = first["lot_id"]


def _veermetlon_supplier():
	"""The MM Vendor Master row that IS Veermetlon.

	Material fetched off a VM challan came from VM, so making the operator also pick the
	supplier is asking them to retype what the fetch already knows. Matched loosely (case
	and spacing) so an existing "veer metlon" / "VeerMetlon" row is reused instead of
	duplicated, and created once if the site has neither.
	"""
	rows = frappe.db.sql(
		"""
		select name from `tabMM Vendor Master`
		where replace(lower(ifnull(vendor_name, name)), ' ', '') like %(pat)s
		order by creation asc
		limit 1
		""",
		{"pat": "%veermetlon%"},
	)
	if rows:
		return rows[0][0]
	try:
		doc = frappe.get_doc({"doctype": "MM Vendor Master", "vendor_name": "Veer Metlon"})
		# The master wants a mobile number and the challan fetch has no way to know one.
		# Inventing a number would be worse than leaving it blank: the row is real and
		# whoever maintains the vendor list fills the contact in.
		doc.flags.ignore_mandatory = True
		doc.insert(ignore_permissions=True)
		return doc.name
	except Exception:
		# A supplier we couldn't resolve is a blank cell the operator fills in — never a
		# reason to fail the challan fetch itself.
		frappe.log_error(title="Veermetlon vendor could not be resolved")
		return None


@frappe.whitelist()
def supplier_options():
	"""Suppliers for the Inward grid's Supplier picker, each with the colours it has
	supplied before.

	The grid keys the colour first, so the picker can lift the suppliers that have
	supplied THAT colour to the top and keep every other one below it — filtered without
	hiding anything, because a colour arriving from a new supplier is ordinary.

	History is both sides: what was bought (purchase orders) and what was received
	(submitted inward rows). A supplier that has done neither still appears, with no
	colours against it.
	"""
	vendors = frappe.get_all(
		"MM Vendor Master",
		fields=["name", "vendor_name"],
		order_by="vendor_name asc, name asc",
		limit_page_length=0,
	)
	colours = {}

	def collect(rows):
		for r in rows:
			colours.setdefault(r.supplier, set()).add(r.colour)

	collect(
		frappe.db.sql(
			"""
			select distinct po.supplier as supplier, po.color as colour
			from `tabMM Purchase Order` po
			where po.docstatus < 2 and ifnull(po.supplier, '') != '' and ifnull(po.color, '') != ''
			""",
			as_dict=True,
		)
	)
	collect(
		frappe.db.sql(
			"""
			select distinct ii.supplier as supplier, ii.color_name as colour
			from `tabMM Inward Item` ii
			join `tabMM Inward` i on i.name = ii.parent
			where i.docstatus = 1 and ifnull(ii.supplier, '') != '' and ifnull(ii.color_name, '') != ''
			""",
			as_dict=True,
		)
	)

	# Who is actually owed to us right now. Inward receives against a purchase order, so a
	# supplier with nothing on order is not a candidate for a delivery — the picker leads
	# with these and the screen can scope to them entirely. "Received" is the only closed
	# state; Pending and Partially Received both still have material to come.
	open_po = {}
	for r in frappe.db.sql(
		"""
		select po.supplier as supplier, po.color as colour, count(*) as pos
		from `tabMM Purchase Order` po
		where po.docstatus < 2 and ifnull(po.supplier, '') != ''
			and ifnull(po.status, 'Pending') != 'Received'
		group by po.supplier, po.color
		""",
		as_dict=True,
	):
		e = open_po.setdefault(r.supplier, {"pos": 0, "colours": set()})
		e["pos"] += int(r.pos or 0)
		if r.colour:
			e["colours"].add(r.colour)

	return [
		{
			"vendor": v.name,
			"vendor_name": v.vendor_name or v.name,
			"colours": sorted(colours.get(v.name, ())),
			"open_po": 1 if v.name in open_po else 0,
			"open_po_count": open_po.get(v.name, {}).get("pos", 0),
			"open_colours": sorted(open_po.get(v.name, {}).get("colours", ())),
		}
		for v in vendors
	]


@frappe.whitelist()
def verify_challan(challan_no):
	"""Verify a challan against Veermetlon and report expected vs already-received, so the
	Inward screen can show a verify panel and flag partial / over-receipt / closed."""
	challan_no = (challan_no or "").strip()
	if not challan_no:
		frappe.throw(_("Enter a challan number."))
	exp = _challan_expected_from_vm(challan_no)
	# Fetching means fetching from Veermetlon, so the prior receipts that count against
	# this challan are Veermetlon's own — another supplier's challan of the same number is
	# a different document and must not show up as "already received".
	vm_supplier = _veermetlon_supplier()
	prior = _prior_receipt(challan_no, supplier=vm_supplier)
	remaining = round(exp["expected_weight"] - prior["received_weight"], 3)
	return {
		"challan_no": challan_no,
		"expected_weight": exp["expected_weight"],
		"expected_box": exp["expected_box"],
		"expected_rolls": exp["expected_rolls"],
		"received_weight": prior["received_weight"],
		"remaining_weight": remaining,
		"closed": prior["closed"],
		"items": exp["items"],
		"matching_orders": exp["matching_orders"],
		"coating": exp["coating"],
		"sales_order": exp["sales_order"],
		# Fetched from VM means supplied by VM — the row's Supplier fills itself in.
		"supplier": vm_supplier,
	}


def _row_challans(items, header_challan: str):
	"""Every distinct challan on the document, in a stable order."""
	return sorted({(i.get("challan_number") or "").strip() or header_challan for i in items} - {""})


def _supplier_on_challan(items, challan: str, header_challan: str):
	"""The supplier this inward's rows put against ONE challan.

	A challan number only identifies a document together with who issued it, so every
	check on a challan is scoped by this. Blank when the rows do not say — which falls
	back to matching on the number alone, the way it always worked."""
	for i in items:
		if ((i.get("challan_number") or "").strip() or header_challan) == challan:
			sup = (i.get("supplier") or "").strip()
			if sup:
				return sup
	return ""


def _order_on_challan(items, challan: str, header_challan: str):
	"""The order this challan's rows were received against, or "" when they disagree.

	Mirrors _supplier_on_challan. Rows of one challan naming DIFFERENT orders cannot be
	scoped to any single one, so the guard falls back to the stricter (supplier, number)
	behaviour rather than picking one of them and letting the others through.
	"""
	seen = {
		(i.get("customer_order") or "").strip()
		for i in items
		if ((i.get("challan_number") or "").strip() or header_challan) == challan
	}
	seen.discard("")
	return seen.pop() if len(seen) == 1 else ""


def _weight_on_challan(items, challan: str, header_challan: str):
	"""Weight and box being received on ONE challan by this inward."""
	w = b = 0.0
	for i in items:
		if ((i.get("challan_number") or "").strip() or header_challan) == challan:
			w += float(i.get("weight") or 0)
			b += float(i.get("qty_box") or 0)
	return round(w, 3), round(b, 3)


@frappe.whitelist()
def post_inward(payload):
	"""Create and submit an MM Inward in one transaction, applying the receipt rules.

	Doing the insert and submit server-side (on a single in-memory document) avoids the
	timestamp-mismatch race the two-call client flow hits.

	Challans are entered per row, so verification is per challan too: `verified_challans`
	names the ones the operator actually fetched from Veermetlon, and each of those is
	re-fetched from VM here (authoritative — the client's numbers are never trusted). For
	every one of them, over-receipt is blocked against that challan's own rows, a challan
	already fully received is blocked, and Complete / Partial is derived from
	expected-vs-received. Rows typed by hand skip VM and are Complete unless the user marks
	the inward partial.
	"""
	data = json.loads(payload) if isinstance(payload, str) else payload
	data["doctype"] = "MM Inward"
	items = data.get("items") or []

	is_partial = bool(data.get("is_partial"))
	this_weight = round(sum(float(i.get("weight") or 0) for i in items), 3)
	data["challan_received_weight"] = this_weight

	# The header keeps the challan only when the whole inward is one challan — a document
	# spanning several of them would otherwise claim to be one of its rows. Everything that
	# matters is read off the rows either way.
	header_challan = (data.get("challan_number") or "").strip()
	row_challans = _row_challans(items, header_challan)
	if not header_challan and len(row_challans) == 1:
		header_challan = row_challans[0]
	data["challan_number"] = header_challan if len(row_challans) <= 1 else ""

	# Same treatment for the order: stamped on the header only when the whole inward is
	# for one order, so Company (and the older per-inward reports) still resolve.
	if not data.get("sales_order"):
		row_orders = {i.get("customer_order") for i in items if i.get("customer_order")}
		if len(row_orders) == 1:
			data["sales_order"] = row_orders.pop()

	# Which challans were fetched from VM and so get verified. `verify_against_vm` is the
	# older single-challan form of the same thing.
	verified = data.pop("verified_challans", None)
	legacy_verify = bool(data.pop("verify_against_vm", False))
	if verified is None:
		verified = [header_challan] if (legacy_verify and header_challan) else []
	elif isinstance(verified, str):
		verified = json.loads(verified)
	known = set(row_challans) | ({header_challan} if header_challan else set())
	verified = sorted({(c or "").strip() for c in verified} & known)

	# Downstream gating: an inward may only be posted against a SUBMITTED order.
	from mahaveermetalic.mahaveer_metallic.doctype.mm_sales_order.mm_sales_order import assert_order_submitted

	# Job work arrives as an inward and there is no order behind it yet — the party's own
	# material has come in to be processed. One is raised here so everything downstream
	# (programs, production, the challan back) hangs off an order like any other work.
	_ensure_job_work_order(data, items)

	orders_ref = {data.get("sales_order")} | {i.get("customer_order") for i in items}
	for o in filter(None, orders_ref):
		assert_order_submitted(o)

	# Lot: one per entry row (colour-wise LT id, reused when a challan already has one).
	# Drives lot_number downstream (roll inventory → cutting → program → production).
	_assign_lots(data)

	if not verified:
		# Manual / no VM verification: Complete unless flagged partial.
		data["receipt_status"] = "Partial" if is_partial else "Complete"
		doc = frappe.get_doc(data)
		doc.insert()  # checks the user may create an inward
		# Posting is the entry itself: anyone who may create one submits it here. Frappe
		# would otherwise ask for EDIT rights to submit, which only Admin holds now.
		doc.flags.ignore_permissions = True
		doc.submit()
		return {"name": doc.name, "receipt_status": doc.receipt_status}

	# Veermetlon-verified path — serialize per challan so check+insert is atomic. Locks are
	# taken in a fixed (sorted) order so two operators posting the same pair of challans
	# can't deadlock on each other.
	challan_supplier = {c: _supplier_on_challan(items, c, header_challan) for c in verified}
	challan_order = {c: _order_on_challan(items, c, header_challan) for c in verified}
	for challan in verified:
		_acquire_challan_lock(challan, challan_supplier[challan], challan_order[challan])
	try:
		over_pct = get_inward_over_tolerance() / 100.0
		expected_w = expected_b = 0.0
		expected_rolls = 0
		reaches_all = True
		for challan in verified:
			exp = _challan_expected_from_vm(challan)
			prior = _prior_receipt(challan, supplier=challan_supplier[challan],
				order=challan_order[challan])
			if prior["closed"]:
				frappe.throw(
					_("Challan {0} is already fully received. No further inward is allowed.").format(challan)
				)
			exp_w, exp_b = exp["expected_weight"], exp["expected_box"]
			this_w, this_b = _weight_on_challan(items, challan, header_challan)
			cum_w = round(prior["received_weight"] + this_w, 3)
			cum_b = round(prior["received_box"] + this_b, 3)

			# Over-receipt: cap on weight when the challan carries a weight target, else on box.
			if exp_w > 0:
				allowed = exp_w + max(_RECEIPT_TOLERANCE, exp_w * over_pct)
				if cum_w > allowed:
					frappe.throw(
						_("Over-receipt blocked: challan {0} expects {1} kg, already received {2} kg, "
							"this inward adds {3} kg (total {4} kg).").format(
							challan, exp_w, prior["received_weight"], this_w, cum_w)
					)
			elif exp_b > 0:
				allowed = exp_b + max(_RECEIPT_TOLERANCE, exp_b * over_pct)
				if cum_b > allowed:
					frappe.throw(
						_("Over-receipt blocked: challan {0} expects {1} box, already received {2} box, "
							"this inward adds {3} box (total {4} box).").format(
							challan, exp_b, prior["received_box"], this_b, cum_b)
					)

			# Complete when the cumulative reaches expected (weight target if any, else box).
			# An empty challan (no weight and no box expected) closes immediately.
			if exp_w > 0:
				reaches = cum_w + _RECEIPT_TOLERANCE >= exp_w
			elif exp_b > 0:
				reaches = cum_b + _RECEIPT_TOLERANCE >= exp_b
			else:
				reaches = True
			reaches_all = reaches_all and reaches
			expected_w += exp_w
			expected_b += exp_b
			expected_rolls += exp["expected_rolls"]

		# One status for the document: Complete only when EVERY verified challan on it is
		# satisfied, so a short row keeps its challan open.
		data["receipt_status"] = "Partial" if (is_partial or not reaches_all) else "Complete"
		data["challan_expected_weight"] = round(expected_w, 3)
		data["challan_expected_box"] = round(expected_b, 3)
		data["challan_expected_rolls"] = expected_rolls

		doc = frappe.get_doc(data)
		doc.insert()
		doc.flags.ignore_permissions = True  # see the manual path above
		doc.submit()
		return {"name": doc.name, "receipt_status": doc.receipt_status}
	finally:
		for challan in verified:
			_release_challan_lock(challan, challan_supplier[challan], challan_order[challan])


def _attach_purchase(by_so):
	"""Hang each order's purchase orders on it — supplier, colour, what was bought and
	what has arrived against it.

	One query for every order in the picker rather than one per order: the picker loads on
	every visit to the Inward screen and a per-order round trip made it the slowest thing
	on the page.
	"""
	from mahaveermetalic.mahaveer_metallic.doctype.mm_purchase_order.mm_purchase_order import _norm

	if not by_so:
		return
	names = list(by_so)
	pos = frappe.get_all(
		"MM Purchase Order",
		filters={"sales_order": ["in", names], "docstatus": ["<", 2]},
		fields=["name", "sales_order", "supplier", "color", "cut", "qty_kg", "qty_box"],
		limit_page_length=0,
	)
	if not pos:
		return
	vendor_names = {
		v.name: (v.vendor_name or v.name)
		for v in frappe.get_all(
			"MM Vendor Master",
			filters={"name": ["in", list({p.supplier for p in pos if p.supplier})]} if any(p.supplier for p in pos) else {"name": ["in", [""]]},
			fields=["name", "vendor_name"],
		)
	}
	# Everything received against these orders, so each PO line can report its own balance.
	received = frappe.db.sql(
		"""
		select ii.customer_order as so, ii.color_name, ii.cut, coalesce(sum(ii.weight), 0) as weight
		from `tabMM Inward Item` ii join `tabMM Inward` i on i.name = ii.parent
		where i.docstatus = 1 and ii.customer_order in %(names)s
		group by ii.customer_order, ii.color_name, ii.cut
		""",
		{"names": names},
		as_dict=True,
	)
	for p in pos:
		o = by_so.get(p.sales_order)
		if not o:
			continue
		want_c, want_cut = _norm(p.color), (p.cut or "").strip()
		got = 0.0
		for r in received:
			if r.so != p.sales_order or _norm(r.color_name) != want_c:
				continue
			# Only enforce cut when BOTH sides carry one — inward may not capture size.
			if want_cut and (r.cut or "").strip() and (r.cut or "").strip() != want_cut:
				continue
			got += float(r.weight or 0)
		bought = round(float(p.qty_kg or 0), 3)
		o["purchase"].append(
			{
				"purchase_order": p.name,
				"supplier": p.supplier,
				"supplier_name": vendor_names.get(p.supplier) or p.supplier,
				"color": p.color,
				"cut": p.cut,
				"qty_kg": bought,
				"qty_box": round(float(p.qty_box or 0), 3),
				"received_kg": round(got, 3),
				"remaining_kg": round(max(0.0, bought - got), 3),
			}
		)


_SO_OPEN_FOR_INWARD = """
	(
		ifnull(so.completed, 0) = 0
		and ifnull(so.production_completed_percent, 0) < 100
		and not (ifnull(so.ordered_weight, 0) > 0 and ifnull(so.required_weight, 0) <= 0)
	)
	or exists (
		select 1 from `tabMM Purchase Order` po
		where po.sales_order = so.name and po.docstatus < 2
			and ifnull(po.status, 'Pending') != 'Received'
	)
"""


@frappe.whitelist()
def sales_order_options(search=None, limit=200, include_closed=0):
	"""Open Sales Orders for the Inward SO picker.

	`include_closed` backs the grid's "Orders: all" switch. The picker offers only open
	orders, which is right until the one being received against was closed a shade early —
	then the operator needs it in the list rather than a dead end. Closed orders come back
	flagged `open = 0` so the picker can group them apart, and posting against one is still
	the server's decision to refuse: this widens what can be SEEN, not what can be received.

	Returns one row per order enriched with customer name, colours, cuts and dates so
	the dropdown can be searched by any of them (order no / customer / colour / date).
	Only APPROVED orders still open for inward are offered — docstatus = 1 (admin-approved),
	production < 100%, and NOT fully inwarded. An order is fully inwarded once its required
	weight drops to ≤ 0; box-only orders (no weight target, ordered_weight = 0) are kept.

	Each order also carries its purchase orders, so picking an order on the Inward grid can
	fill in the Supplier it was bought from and show what the PURCHASE (not the sale) still
	has outstanding — 900 sold against 1,200 bought means 300 kg arrives that no sales
	order is waiting for.
	"""
	limit = int(limit or 200)
	include_closed = frappe.utils.cint(include_closed)
	rows = frappe.db.sql(
		"""
		select so.name as sales_order, so.party, pm.party_name, so.company_name,
			so.delivery_date, so.transaction_date,
			so.ordered_weight, so.required_weight,
			soi.color_name, soi.cut, soi.qty_box
		from `tabMM Sales Order` so
		left join `tabMM Party Master` pm on pm.name = so.party
		left join `tabMM Sales Order Item` soi on soi.parent = so.name
		where so.docstatus = 1
			-- A completed order is not open for inward, however it was completed. Without
			-- this it kept appearing in the picker as though it were still open.
			--
			-- …UNLESS its PURCHASE order still has material to come. 900 kg sold against
			-- 1,200 kg bought closes the sale at 910 and still leaves 290 kg on the road:
			-- that surplus arrives against this order and has nowhere else to be received,
			-- so the order has to stay pickable until the PO is met. Those rows are keyed
			-- Stock Only and fulfil nothing — see MM Inward Item.to_inventory.
			and ({open_only})
		-- FIFO: the order that came in first is filled first. This listed the NEWEST
		-- order at the top, so the newest was the one picked by default and the oldest
		-- sank down the list as more arrived — the queue ran backwards.
		--
		-- Tie-broken on `creation`, not `modified`: editing an old order must not shuffle
		-- it to a different place in the queue.
		order by so.transaction_date asc, so.creation asc
		""".format(open_only="1=1" if include_closed else _SO_OPEN_FOR_INWARD),
		as_dict=True,
	)
	by_so, order = {}, []
	for r in rows:
		o = by_so.get(r.sales_order)
		if not o:
			o = {
				"sales_order": r.sales_order,
				"party": r.party,
				"party_name": r.party_name or r.party,
				# Carried so picking an order fills the inward's Company by itself.
				"company_name": r.company_name,
				"delivery_date": str(r.delivery_date) if r.delivery_date else None,
				"transaction_date": str(r.transaction_date) if r.transaction_date else None,
				"ordered_weight": r.ordered_weight,
				"required_weight": r.required_weight,
				# Box count and outstanding weight, so picking an order can fill the roll
				# line's Qty and Weight instead of the operator re-reading the order.
				"ordered_box": 0.0,
				"colours": [],
				"cuts": [],
				# Filled below: [{supplier, color, cut, qty_kg, received_kg}] per PO line.
				"purchase": [],
			}
			by_so[r.sales_order] = o
			order.append(r.sales_order)
		if r.color_name and r.color_name not in o["colours"]:
			o["colours"].append(r.color_name)
		if r.cut and r.cut not in o["cuts"]:
			o["cuts"].append(r.cut)
		o["ordered_box"] = round(o["ordered_box"] + frappe.utils.flt(r.qty_box), 3)
	# What is still outstanding on the order, which is what an inward is about to cover.
	for o in by_so.values():
		# Stock-only rows are surplus, not fulfilment — the same exclusion the weight
		# figures use, so Qty and Weight prefill from the same idea of "still outstanding".
		received_box = frappe.db.sql(
			"""select coalesce(sum(ii.qty_box), 0)
			from `tabMM Inward Item` ii join `tabMM Inward` i on i.name = ii.parent
			where ii.customer_order = %s and i.docstatus = 1
				and ifnull(ii.to_inventory, 0) = 0""",
			(o["sales_order"],),
		)[0][0] or 0
		o["required_box"] = round(max(0.0, o["ordered_box"] - frappe.utils.flt(received_box)), 3)
	_attach_purchase(by_so)
	# An order kept alive only by its purchase order is a different thing to pick, and the
	# picker says so: it takes Stock Only rows, not fulfilment.
	for o in by_so.values():
		outstanding = round(sum(p["remaining_kg"] for p in o["purchase"]), 3)
		o["purchase_remaining"] = outstanding
		o["stock_only"] = 1 if (float(o["required_weight"] or 0) <= 0 and outstanding > 0) else 0
	if include_closed:
		# Which of these would have been offered anyway, so "all" can show the closed ones
		# under their own heading instead of mixing them into the queue.
		still_open = {
			r[0]
			for r in frappe.db.sql(
				"select so.name from `tabMM Sales Order` so where so.docstatus = 1 and ({0})".format(
					_SO_OPEN_FOR_INWARD
				)
			)
		}
		for o in by_so.values():
			o["open"] = 1 if o["sales_order"] in still_open else 0
	else:
		for o in by_so.values():
			o["open"] = 1
	out = [by_so[k] for k in order]
	if search:
		s = search.strip().lower()

		def hit(o):
			hay = " ".join(
				[o["sales_order"] or "", o["party_name"] or "", " ".join(o["colours"]),
				 " ".join(o["cuts"]), o["delivery_date"] or ""]
			).lower()
			return s in hay

		out = [o for o in out if hit(o)]
	return out[:limit]


@frappe.whitelist()
def sales_order_detail(sales_order):
	"""Header + line items of a Sales Order, to auto-form Inward rows in manual entry.

	The Material Received rows on the Inward screen are seeded from these items
	(colour, cut and qty/weight). Roll numbers aren't on the order, so those stay
	blank for the user to fill; quantities remain editable after seeding.
	"""
	if not sales_order or not frappe.db.exists("MM Sales Order", sales_order):
		frappe.throw(_("Sales Order {0} not found.").format(sales_order or ""))
	so = frappe.get_doc("MM Sales Order", sales_order)
	party_name = (
		frappe.db.get_value("MM Party Master", so.party, "party_name") or so.party
	) if so.party else None
	return {
		"sales_order": so.name,
		"party": so.party,
		"party_name": party_name,
		"branch": so.branch,
		"location": so.location,
		"delivery_date": str(so.delivery_date) if so.delivery_date else None,
		"transaction_date": str(so.transaction_date) if so.transaction_date else None,
		"items": [
			{
				"color": it.color_name,
				"cut": it.cut,
				"qty_box": it.qty_box or 0,
				"qty_weight": it.qty_weight or 0,
			}
			for it in (so.items or [])
		],
	}


@frappe.whitelist()
def recent_inwards(limit=30):
	"""Recently posted inwards, summarised — drives the Inward-screen list.

	Each row carries its challan/lot/location/order plus the party name and a rollup of
	the rolls received (colours, roll count, boxes and weight).
	"""
	rows = frappe.get_all(
		"MM Inward",
		# Posted AND cancelled — a cancelled inward stays visible (its stock was reversed).
		filters={"docstatus": ["in", [1, 2]]},
		fields=[
			"name", "posting_date", "lot_number", "location", "branch",
			"sales_order", "party", "challan_number", "receipt_status", "docstatus",
		],
		order_by="creation desc",
		limit_page_length=int(limit),
	)
	for r in rows:
		items = frappe.get_all(
			"MM Inward Item",
			filters={"parent": r["name"]},
			fields=["color_name", "weight", "qty_box", "customer_order"],
		)
		r["colours"] = ", ".join(sorted({i.color_name for i in items if i.color_name}))
		r["rolls"] = len(items)
		r["total_box"] = round(sum(i.qty_box or 0 for i in items), 3)
		r["total_weight"] = round(sum(i.weight or 0 for i in items), 3)
		r["party_name"] = (
			frappe.db.get_value("MM Party Master", r["party"], "party_name") or r["party"]
		) if r.get("party") else None
		# Allocated when every line already points at an order.
		r["allocated"] = bool(items) and all(i.customer_order for i in items)
	return rows


@frappe.whitelist()
def post_gr(inward, items=None, reason=None):
	"""Raise a GOODS RETURN against a posted inward.

	This is what the register offers instead of Cancel, and it is a different statement.
	Cancelling says the inward never happened and erases it; a GR says the rolls arrived and
	then went back. So the original STAYS SUBMITTED — marked returned — and the return is
	posted as its own inward whose rolls carry NEGATIVE weight. That negative entry is what
	takes the material out of stock, posts the OUT ledger movement, and nets the quantity off
	the register and off the order's inwarded weight: the inward stops showing that qty
	without the history losing the fact that it came in.

	`items` limits the return to particular MM Inward Item rows (a bad roll out of ten);
	omitted, the whole inward is returned.
	"""
	if not inward or not frappe.db.exists("MM Inward", inward):
		frappe.throw(_("Inward {0} not found.").format(inward or ""))
	src = frappe.get_doc("MM Inward", inward)
	if src.docstatus != 1:
		frappe.throw(_("Only a submitted inward can be returned."))
	if src.is_gr:
		frappe.throw(_("{0} is itself a goods return.").format(inward))

	wanted = json.loads(items) if isinstance(items, str) else items
	wanted = {w for w in (wanted or []) if w}
	rows = [r for r in src.items if not wanted or r.name in wanted]
	if not rows:
		frappe.throw(_("Nothing selected to return."))

	# A roll that has gone to cutting cannot be handed back: its weight has been consumed
	# into patti and a program may already be planned on it, so the return would take out
	# material the floor has already worked. Cancel the cutting first — that releases the
	# roll (MMCutting._release_inward_entries) and brings it back within reach.
	blocked = [r for r in rows if r.cutting or (r.cut_status or "") == "In Cutting"]
	if blocked:
		frappe.throw(
			_("These rolls have gone to cutting, so they can't be returned: {0}. Cancel the "
			  "cutting first.").format(
				", ".join(sorted({(r.roll_name or r.color_name or str(r.idx)) for r in blocked}))
			)
		)

	# What is left to return: an earlier GR may already have taken some of it back.
	#
	# Matched on the SOURCE ROW, because the obvious key does not identify a roll. A lot
	# arrives as many rolls weighed under one colour and one lot, and most carry no roll
	# number of their own — so (roll, colour, lot) is the same tuple for every one of them,
	# and returning the first read as having returned all ten.
	#
	# `legacy` catches GR rows posted before that link existed and too ambiguous for the
	# patch to backfill. Its bucket is charged against EVERY sibling sharing the tuple,
	# which can only ever refuse a return that was already made — the safe direction to
	# be wrong in, and the one those rows were posted under anyway (whole-receipt returns).
	by_row, legacy = {}, {}
	for prev in frappe.get_all(
		"MM Inward", filters={"gr_against": inward, "is_gr": 1, "docstatus": 1}, pluck="name"
	):
		for r in frappe.get_all(
			"MM Inward Item",
			filters={"parent": prev},
			fields=["roll_name", "color_name", "lot_number", "weight", "qty_box", "gr_against_row"],
		):
			bucket = by_row if r.gr_against_row else legacy
			key = r.gr_against_row or (r.roll_name or "", r.color_name or "", r.lot_number or "")
			acc = bucket.setdefault(key, [0.0, 0.0])
			acc[0] += abs(float(r.weight or 0))
			acc[1] += abs(float(r.qty_box or 0))

	gr_items = []
	for r in rows:
		key = (r.roll_name or "", r.color_name or "", r.lot_number or "")
		mine, old = by_row.get(r.name, [0.0, 0.0]), legacy.get(key, [0.0, 0.0])
		done_w, done_b = mine[0] + old[0], mine[1] + old[1]
		left_w = round(float(r.weight or 0) - done_w, 3)
		left_b = round(float(r.qty_box or 0) - done_b, 3)
		if left_w <= 0 and left_b <= 0:
			continue
		gr_items.append(
			{
				"idx": len(gr_items) + 1,
				# Which roll this hands back — see the matching note above.
				"gr_against_row": r.name,
				"job_work": r.job_work,
				"supplier": r.supplier,
				"challan_number": r.challan_number,
				"customer_order": r.customer_order,
				# The return belongs to the SAME lot — it is that material going back, not
				# new material arriving, so no lot is allocated for it.
				"lot": r.lot,
				"lot_number": r.lot_number,
				"roll_name": r.roll_name,
				"color_name": r.color_name,
				"cut": r.cut,
				"qty_box": -left_b if left_b > 0 else 0,
				"weight": -left_w if left_w > 0 else 0,
			}
		)
	if not gr_items:
		frappe.throw(_("Everything on inward {0} has already been returned.").format(inward))

	gr = frappe.get_doc(
		{
			"doctype": "MM Inward",
			"is_gr": 1,
			"gr_against": inward,
			"gr_reason": (reason or "").strip() or None,
			"posting_date": frappe.utils.nowdate(),
			"branch": src.branch,
			"location": src.location,
			"company_name": src.company_name,
			"party": src.party,
			"sales_order": src.sales_order,
			"challan_number": src.challan_number,
			"item_type": src.item_type,
			"lot": src.lot,
			"lot_number": src.lot_number,
			"receipt_status": src.receipt_status,
			"items": gr_items,
		}
	)
	gr.insert()
	gr.flags.ignore_permissions = True  # a return is a new entry, submitted as it is posted
	gr.submit()
	returned_weight = round(sum(abs(float(i["weight"] or 0)) for i in gr_items), 3)
	return {
		"gr": gr.name,
		"against": inward,
		"rolls": len(gr_items),
		"returned_weight": returned_weight,
	}


@frappe.whitelist()
def cancel_inward(inward):
	"""Cancel a posted inward. MM Inward.on_cancel reverses the roll inventory it added
	and posts the matching OUT stock-ledger entries, so stock and ledger stay in step."""
	require_admin(_("cancel an inward"))
	if not inward or not frappe.db.exists("MM Inward", inward):
		frappe.throw(_("Inward {0} not found.").format(inward or ""))
	doc = frappe.get_doc("MM Inward", inward)
	if doc.docstatus == 2:
		frappe.throw(_("Inward {0} is already cancelled.").format(inward))
	if doc.docstatus == 0:
		frappe.throw(_("Inward {0} is a draft — nothing posted to reverse.").format(inward))
	# A roll that has gone to cutting cannot be un-received: its weight has been consumed
	# into patti, so reversing the receipt would pull stock that is no longer there. The
	# inventory guard does stop it — with "Available stock cannot be negative", which tells
	# the operator nothing about what to do. Name the cutting and the order of operations,
	# the same way the dispatch check below already does.
	cut = frappe.db.sql(
		"""
		select ii.roll_name, ii.color_name, ii.cutting
		from `tabMM Inward Item` ii
		where ii.parent = %s and (ii.cutting is not null or ii.cut_status = 'In Cutting')
		limit 1
		""",
		(doc.name,),
		as_dict=True,
	)
	if cut:
		frappe.throw(
			_("This inward can't be cancelled — roll {0} has already gone to cutting ({1}). "
			  "Cancel that cutting first.").format(
				cut[0].roll_name or cut[0].color_name or "—", cut[0].cutting or "—")
		)
	doc.cancel()
	return {"inward": doc.name, "docstatus": doc.docstatus}


@frappe.whitelist()
def allocate_inward_to_order(inward, sales_order):
	"""Match a posted inward to a Sales Order after the fact: point every line (and the
	header) at the order, then refresh fulfilment on the new order and any the inward
	was previously tied to."""
	require_admin(_("move a saved inward to another order"))
	if not frappe.db.exists("MM Inward", inward):
		frappe.throw(_("Inward {0} not found.").format(inward))
	if not frappe.db.exists("MM Sales Order", sales_order):
		frappe.throw(_("Sales Order {0} not found.").format(sales_order))

	from mahaveermetalic.mahaveer_metallic.doctype.mm_sales_order.mm_sales_order import (
		recalculate_order_fulfilment,
	)

	affected = set()
	prev = frappe.db.get_value("MM Inward", inward, "sales_order")
	if prev:
		affected.add(prev)
	for it in frappe.get_all("MM Inward Item", filters={"parent": inward}, fields=["name", "customer_order"]):
		if it.customer_order:
			affected.add(it.customer_order)
		frappe.db.set_value("MM Inward Item", it.name, "customer_order", sales_order, update_modified=False)
	frappe.db.set_value("MM Inward", inward, "sales_order", sales_order, update_modified=False)
	affected.add(sales_order)
	for so in affected:
		recalculate_order_fulfilment(so)
	return {"inward": inward, "sales_order": sales_order, "refreshed": sorted(affected)}


@frappe.whitelist()
def set_inward_status(inward, status, reason=None):
	"""Admin override of a posted inward's receipt status.

	The status is normally derived — Complete once the challan's weight is met, Partial
	while short. Reality does not always agree: a supplier confirms nothing more is
	coming on a short delivery, or a challan's expected weight was wrong to begin with.
	Rather than have the floor post a phantom inward to force the number, an admin can
	say so directly.

	Only the status moves. The stock already posted is untouched, because the material
	that arrived is not in question — only whether more is still expected.
	"""
	from mahaveermetalic.mahaveer_metallic.doctype.mm_sales_order.mm_sales_order import (
		is_mm_admin,
		recalculate_order_fulfilment,
	)

	if not is_mm_admin():
		frappe.throw(_("Only an admin can change an inward's status."))
	if status not in ("Complete", "Partial"):
		frappe.throw(_("Status must be Complete or Partial."))

	doc = frappe.get_doc("MM Inward", inward)
	if doc.docstatus != 1:
		frappe.throw(_("Only a submitted inward's status can be changed."))
	if doc.receipt_status == status:
		return {"inward": doc.name, "receipt_status": status, "changed": False}

	before = doc.receipt_status
	# db_set, not save: a submitted doc would re-run validation and the derivation would
	# simply overwrite the override we are making.
	doc.db_set("receipt_status", status, update_modified=False)
	doc.db_set("is_partial", 1 if status == "Partial" else 0, update_modified=False)

	doc.add_comment(
		"Comment",
		_("Receipt status changed {0} → {1} by {2}{3}").format(
			before or "—", status, frappe.session.user, f": {reason}" if reason else ""
		),
	)

	# A challan reopened or closed by hand changes what the order is still owed.
	for order in {i.customer_order for i in doc.items if i.customer_order} | {doc.sales_order}:
		if order:
			recalculate_order_fulfilment(order)

	return {"inward": doc.name, "receipt_status": status, "changed": True, "was": before}


# ── Correcting a receipt after the fact ───────────────────────────────────────────────
#
# A roll is keyed at the weighing scale, at speed, and two things are got wrong often
# enough to need fixing without unpicking the receipt: the CHALLAN NUMBER it arrived on,
# and the ORDER it belongs to. Neither is a statement about material — the rolls came in
# and are in stock whichever number is written beside them — so they are corrections, not
# a goods return.
#
# CUTTING IS THE CUT-OFF, and it is the same cut-off for a per-roll GR. Once a roll has
# gone to cutting its weight has been consumed into patti, a program may be planned on it
# and production measured against it; moving it to another order or handing it back then
# would restate figures the floor has already worked to. Cancel the cutting first, which
# releases the roll (MMCutting._release_inward_entries) and brings these back.


def _row_with_parent(row):
	"""One inward row and the receipt it sits on, in a single read."""
	hit = frappe.db.sql(
		"""
		select ii.name, ii.parent, ii.idx, ii.cutting, ii.cut_status, ii.customer_order,
			ii.challan_number, ii.weight, ii.qty_box, ii.color_name, ii.roll_name,
			ii.cut, ii.lot, ii.lot_number,
			ii.supplier, ifnull(ii.to_inventory, 0) as to_inventory,
			i.docstatus, ifnull(i.is_gr, 0) as is_gr, ifnull(i.gr_returned, 0) as gr_returned,
			i.sales_order as header_order, i.challan_number as header_challan,
			i.location, i.branch, i.posting_date, i.item_type,
			i.lot_number as header_lot
		from `tabMM Inward Item` ii join `tabMM Inward` i on i.name = ii.parent
		where ii.name = %s
		""",
		(row,),
		as_dict=True,
	)
	if not hit:
		frappe.throw(_("Inward roll {0} not found.").format(row or ""))
	return hit[0]


def row_block_reason(row):
	"""Why this roll can no longer be corrected or returned — or None when it can.

	Returned as a reason rather than a bare boolean so the register can say WHICH wall it
	hit, and so the screen and the server agree on the answer instead of the screen
	guessing from the columns it happens to show.
	"""
	if int(row.get("docstatus") or 0) != 1:
		return _("Only a posted inward can be changed.")
	if int(row.get("is_gr") or 0):
		return _("This is a goods return — correct the receipt it returns instead.")
	if row.get("cutting") or (row.get("cut_status") or "") == "In Cutting":
		return _("Roll {0} has gone to cutting ({1}). Cancel that cutting first.").format(
			row.get("roll_name") or row.get("color_name") or "—", row.get("cutting") or "—"
		)
	return None


def _assert_row_correctable(row):
	reason = row_block_reason(row)
	if reason:
		frappe.throw(reason)
	return row


def _assert_order_has_room(order, weight, box=0, exclude_row=None):
	"""The correction path's ceiling — the SAME one the door applies.

	It was a second implementation, and the two promptly disagreed about which dimension an
	order is measured in: the door capped a box order in boxes while this read only kilos,
	so a box order's box ceiling could be walked past one reassigned roll at a time. Making
	them agree by rewriting this one in boxes then left the WEIGHT dimension unmeasured, and
	a 0-box roll of any size landed on a full box order. Two copies of a rule is two rules.
	There is one now, and it measures both.
	"""
	from mahaveermetalic.mahaveer_metallic.doctype.mm_inward.mm_inward import assert_order_room

	assert_order_room(order, weight, box, exclude_row=exclude_row)


def _resync_inward_order(inward):
	"""Re-derive an inward's header order from its rows — one order, or none.

	The same rule post_inward applies when it first stamps the header: it carries an order
	only when the WHOLE receipt is for that one order, because a header that names one of
	several rows is a claim about material it does not cover.
	"""
	rows = [
		(r[0] or "")
		for r in frappe.db.sql(
			"select customer_order from `tabMM Inward Item` where parent = %s", (inward,)
		)
	]
	# A BLANK ROW IS A DISAGREEMENT, not an abstention. Blanks were discarded before the
	# count, and both halves of that were wrong in the same way — because every reader
	# resolves a blank row through the header (coalesce(row.customer_order, header)):
	#   · clearing one row of a multi-row receipt left the header still naming the order,
	#     so the roll just taken OFF it went on being listed under it — the very bug the
	#     resync was written to close, merely narrowed to receipts with more than one row;
	#   · allocating one row of an unallocated receipt PROMOTED the header, dragging its
	#     still-blank siblings under an order nobody had put them on.
	# The header speaks for the whole receipt or it says nothing.
	first = rows[0] if rows else ""
	agreed = bool(first) and all(r == first for r in rows)
	frappe.db.set_value(
		"MM Inward", inward, "sales_order", first if agreed else None, update_modified=False
	)



def _refile_row_stock(r, *, colour, lot_number, roll, weight, box):
	"""Move this roll's contribution in MM Roll Inventory when it is corrected.

	The receipt posted the roll into a row keyed (location, branch, lot, colour, roll), and
	every picker on the floor reads those rows. So changing the roll's colour, its number,
	its lot or its weight is not a change to a line of text — the stock has to move with it.
	Writing the new figures onto the child row alone would leave the register saying one
	thing and the shop's stock another, which is the disagreement the whole register exists
	to prevent.

	Same key, new amounts  -> adjust that row by the difference.
	New key                -> take the whole of the old amount off the old row and put the
	                          new amount on the new one, creating it if this is the first
	                          roll to land there.

	Refuses rather than inventing negative stock: material that has already been cut or
	dispatched is no longer this row's to move, and the roll-inventory guard would only say
	"available stock cannot be negative", which names neither the roll nor the remedy.
	"""
	from mahaveermetalic.mahaveer_metallic import stock_ledger
	from mahaveermetalic.mahaveer_metallic.doctype.mm_inward.mm_inward import find_roll_row

	old_lot = r.lot_number or r.header_lot
	same_key = (
		(colour or "") == (r.color_name or "")
		and (roll or "") == (r.roll_name or "")
		and (lot_number or "") == (old_lot or "")
	)
	d_w = round(float(weight) - float(r.weight or 0), 3)
	d_b = round(float(box) - float(r.qty_box or 0), 3)
	if same_key and not d_w and not d_b:
		return

	def _row(colour_, lot_, roll_, legacy=False):
		"""`legacy` widens the match to the pre-roll key, and is for finding where stock
		ALREADY WENT — never for deciding where it should land. Used on the destination it
		hands back the old row itself, so the move subtracts the weight and adds it straight
		back to the same place: the rename appears to work and the stock never moves."""
		name = find_roll_row(r.location, r.branch, colour_, lot_, roll_, allow_legacy=legacy)
		return frappe.get_doc("MM Roll Inventory", name) if name else None

	def _post(doc, in_w, out_w, in_b, out_b, note):
		stock_ledger.post_movement(
			voucher_type="Adjustment", voucher_no=r.parent, branch=r.branch,
			location=r.location, lot_number=doc.lot_number, color_name=doc.color_name,
			roll_no=doc.roll_no, item_type=r.item_type,
			in_weight=in_w, out_weight=out_w, in_box=in_b, out_box=out_b,
			balance_weight=doc.stock_weight, balance_box=doc.stock_box,
			customer_order=r.customer_order, challan_number=r.challan_number,
			remarks=note,
		)

	def _take(doc, w, b, what):
		"""Remove w/b from doc, refusing to go below what is actually there."""
		have_w, have_b = float(doc.stock_weight or 0), float(doc.stock_box or 0)
		if round(have_w - w, 3) < 0 or round(have_b - b, 3) < 0:
			frappe.throw(
				_("Only {0} kg / {1} box of {2} is still in stock, so this roll can no longer "
				  "be corrected to {3}. Some of it has been cut or dispatched — reverse that "
				  "first.").format(round(have_w, 3), round(have_b, 3), what,
					f"{round(weight, 3)} kg / {round(box, 3)} box")
			)
		doc.stock_weight = round(have_w - w, 3)
		doc.stock_box = round(have_b - b, 3)
		doc.save(ignore_permissions=True)

	if same_key:
		doc = _row(r.color_name, old_lot, r.roll_name, legacy=True)
		if not doc:
			frappe.throw(
				_("No stock row for {0} / lot {1} — this roll's stock has already been moved "
				  "or reversed, so it cannot be corrected here.").format(
					r.color_name or "—", old_lot or "—")
			)
		if d_w < 0 or d_b < 0:
			_take(doc, max(0.0, -d_w), max(0.0, -d_b), f"{r.color_name} / {old_lot or '—'}")
		else:
			doc.stock_weight = round(float(doc.stock_weight or 0) + max(0.0, d_w), 3)
			doc.stock_box = round(float(doc.stock_box or 0) + max(0.0, d_b), 3)
			doc.save(ignore_permissions=True)
		_post(doc, max(0.0, d_w), max(0.0, -d_w), max(0.0, d_b), max(0.0, -d_b),
			_("Inward corrected"))
		return

	# The key itself moved: unwind the old contribution, then lay down the new one.
	src = _row(r.color_name, old_lot, r.roll_name, legacy=True)
	if not src:
		frappe.throw(
			_("No stock row for {0} / lot {1} — this roll's stock has already been moved or "
			  "reversed, so it cannot be corrected here.").format(
				r.color_name or "—", old_lot or "—")
		)
	_take(src, float(r.weight or 0), float(r.qty_box or 0), f"{r.color_name} / {old_lot or '—'}")
	_post(src, 0, float(r.weight or 0), 0, float(r.qty_box or 0), _("Corrected off this roll"))

	dst = _row(colour, lot_number, roll)
	if dst:
		dst.stock_weight = round(float(dst.stock_weight or 0) + float(weight), 3)
		dst.stock_box = round(float(dst.stock_box or 0) + float(box), 3)
		dst.save(ignore_permissions=True)
	else:
		dst = frappe.get_doc({
			"doctype": "MM Roll Inventory", "roll_no": roll, "lot_number": lot_number,
			"branch": r.branch, "location": r.location, "supplier": r.supplier,
			"color_name": colour, "item_type": r.item_type,
			"stock_weight": float(weight), "stock_box": float(box),
		})
		dst.insert(ignore_permissions=True)
	_post(dst, float(weight), 0, float(box), 0, _("Corrected onto this roll"))


@frappe.whitelist()
def correct_inward_roll(row, challan_no=None, sales_order=None, supplier=None, cut=None,
		roll_name=None, color_name=None, weight=None, qty_box=None, posting_date=None):
	"""Correct one received roll — any of it, after the fact.

	SCOPE IS PER FIELD, and the split is not a slip:

	  · PER ROLL — the order it is for, the supplier it came from, its number, its size and
	    its colour. A lot arrives as many rolls and they do not all have to be the same
	    thing; correcting them one at a time is the whole point of a roll-wise register.

	  · PER INWARD — the challan number and the receipt date. Both are properties of the
	    DELIVERY, not of one roll on it. Half-renaming a challan would leave one receipt
	    claiming to be two, and the receipt ceiling (_prior_receipt / challan_closed_by) is
	    computed per challan, so a split number would be measured against the wrong one.
	    They land on the header and on every row — including rows already cut, because a
	    paper reference on a consumed roll is still that roll's reference and leaving it
	    stale is worse than moving it.

	THE ORDER OWNS THE COLOUR. An order is placed for a named colour, so material received
	against it IS that colour by definition — changing it would not correct anything, it
	would file the receipt against an order that never asked for it. So the colour may only
	be corrected on a roll that is on NO order; clear the order first if it is genuinely the
	wrong colour. This is the same rule the entry grid enforces by locking the field.

	STOCK MOVES WITH THE CORRECTION. Colour, roll number and the two quantities are all part
	of what the shop has on the floor, so `_refile_row_stock` moves the material rather than
	just rewriting the line — and refuses when the stock has already been cut or dispatched
	away. A colour change also re-points the LOT, because a lot is keyed (challan, colour)
	and one that disagreed with its own row's colour would file this roll's history, and its
	remarks, under material it is not.

	Pass "" to clear a field, omit the argument to leave it alone.
	"""
	require_admin(_("correct a saved inward roll"))
	from mahaveermetalic.mahaveer_metallic.doctype.mm_sales_order.mm_sales_order import (
		assert_order_submitted,
		recalculate_order_fulfilment,
	)
	from mahaveermetalic.mahaveer_metallic.doctype.mm_purchase_order.mm_purchase_order import (
		recompute_po_status_for_order,
	)
	from mahaveermetalic.mahaveer_metallic.doctype.mm_lot.mm_lot import resolve_lot

	r = _assert_row_correctable(_row_with_parent(row))
	changed = {}
	affected_orders = set()
	row_fields = {}

	def _txt(v):
		return (v or "").strip() or None

	# ── What this roll ends up being. Resolved first, together, because the ceiling and
	#    the stock move both need the FINAL shape, not one field at a time.
	new_order = _txt(sales_order) if sales_order is not None else (r.customer_order or None)
	new_colour = _txt(color_name) if color_name is not None else (r.color_name or None)
	new_roll = (roll_name.strip() if roll_name is not None else (r.roll_name or "")) or ""
	new_weight = round(float(weight), 3) if weight not in (None, "") else float(r.weight or 0)
	new_box = round(float(qty_box), 3) if qty_box not in (None, "") else float(r.qty_box or 0)

	if new_weight < 0 or new_box < 0:
		frappe.throw(_("Weight and box cannot be negative."))
	if not new_colour:
		frappe.throw(_("A roll has to have a colour."))
	if new_weight <= 0 and new_box <= 0:
		frappe.throw(_("Enter a weight or a box quantity for this roll."))

	# ── The order owns the colour ──
	colour_moved = (new_colour or "") != (r.color_name or "")
	if colour_moved and new_order:
		frappe.throw(
			_("Order {0} is for {1}, so this roll's colour can't be changed while it is on "
			  "that order. Clear the order first if the colour is genuinely wrong.").format(
				new_order, r.color_name or "—")
		)

	# ── The order this roll is for (this row only) ──
	if sales_order is not None and new_order != (r.customer_order or None):
		if new_order:
			if not frappe.db.exists("MM Sales Order", new_order):
				frappe.throw(_("Sales Order {0} not found.").format(new_order))
			assert_order_submitted(new_order)
		if r.customer_order:
			affected_orders.add(r.customer_order)
		if new_order:
			affected_orders.add(new_order)
		row_fields["customer_order"] = new_order
		changed["customer_order"] = new_order

	# ── The ceiling, measured on what the roll is ABOUT to be, against the order it is
	#    about to be on. Stock-only rows fulfil nothing and are never measured.
	if new_order and not r.to_inventory:
		_assert_order_has_room(new_order, new_weight, new_box, exclude_row=r.name)
	elif r.customer_order and not r.to_inventory and (new_weight, new_box) != (
		float(r.weight or 0), float(r.qty_box or 0)
	):
		_assert_order_has_room(r.customer_order, new_weight, new_box, exclude_row=r.name)
		affected_orders.add(r.customer_order)

	# ── A new colour needs the lot that belongs to it ──
	new_lot_name, new_lot_id = r.lot, (r.lot_number or r.header_lot)
	if colour_moved:
		res = resolve_lot(
			color=new_colour,
			challan_number=_txt(r.challan_number or r.header_challan),
			posting_date=r.posting_date,
		)
		new_lot_name, new_lot_id = res["lot"], res["lot_id"]
		row_fields["lot"], row_fields["lot_number"] = new_lot_name, new_lot_id
		changed["lot"] = new_lot_id

	# ── Move the material, then write the line ──
	_refile_row_stock(r, colour=new_colour, lot_number=new_lot_id, roll=new_roll,
		weight=new_weight, box=new_box)

	if colour_moved:
		row_fields["color_name"] = new_colour
		changed["color_name"] = new_colour
	if roll_name is not None and new_roll != (r.roll_name or ""):
		row_fields["roll_name"] = new_roll or None
		changed["roll_name"] = new_roll or "—"
	if weight is not None and new_weight != float(r.weight or 0):
		row_fields["weight"] = new_weight
		changed["weight"] = new_weight
	if qty_box is not None and new_box != float(r.qty_box or 0):
		row_fields["qty_box"] = new_box
		changed["qty_box"] = new_box
	if supplier is not None and _txt(supplier) != (r.supplier or None):
		want = _txt(supplier)
		if want and not frappe.db.exists("MM Vendor Master", want):
			frappe.throw(_("Supplier {0} not found.").format(want))
		row_fields["supplier"] = want
		changed["supplier"] = want
	if cut is not None and _txt(cut) != (r.cut or None):
		want = _txt(cut)
		if want and re.search(r"[A-Za-z]", want):
			frappe.throw(_("Size must not contain letters (digits only, e.g. 50/85)."))
		row_fields["cut"] = want
		changed["cut"] = want

	if row_fields:
		frappe.db.set_value("MM Inward Item", r.name, row_fields, update_modified=False)
	if "customer_order" in row_fields:
		# THE HEADER IS A SUMMARY OF THE ROWS, NOT A STAMP — see _resync_inward_order.
		_resync_inward_order(r.parent)
	if r.customer_order and not affected_orders and (
		"weight" in row_fields or "qty_box" in row_fields
	):
		affected_orders.add(r.customer_order)

	# ── The challan this receipt came in on (the whole inward) ──
	if challan_no is not None:
		want = _txt(challan_no)
		current = (r.challan_number or r.header_challan or None)
		if want != current:
			if want:
				# Do not let a correction file this receipt under a challan another
				# receipt has already closed — that challan is finished and nothing more
				# may be received on it, which is precisely what this would claim.
				closed_by = challan_closed_by(want, exclude=r.parent, supplier=r.supplier,
					order=r.customer_order)
				if closed_by:
					frappe.throw(
						_("Challan {0} was already fully received on inward {1}, so this "
						  "receipt can't be filed under it.").format(want, closed_by)
					)
			frappe.db.sql(
				"update `tabMM Inward Item` set challan_number = %(ch)s where parent = %(p)s",
				{"ch": want, "p": r.parent},
			)
			frappe.db.set_value("MM Inward", r.parent, "challan_number", want, update_modified=False)
			changed["challan_number"] = want

	# ── The date the receipt came in on (the whole inward, same reasoning) ──
	if posting_date is not None:
		want = _txt(posting_date)
		if want and str(want) != str(r.posting_date):
			frappe.db.set_value("MM Inward", r.parent, "posting_date", want, update_modified=False)
			changed["posting_date"] = want

	if not changed:
		return {"row": r.name, "inward": r.parent, "changed": {}}

	# The order's received weight moves with the roll, both ways.
	for order in filter(None, affected_orders):
		recalculate_order_fulfilment(order)
		recompute_po_status_for_order(order)

	frappe.get_doc("MM Inward", r.parent).add_comment(
		"Comment",
		_("Roll {0} corrected by {1}: {2}").format(
			r.roll_name or r.color_name or r.idx,
			frappe.session.user,
			", ".join(f"{k} → {v or '—'}" for k, v in sorted(changed.items())),
		),
	)
	return {"row": r.name, "inward": r.parent, "changed": changed}
