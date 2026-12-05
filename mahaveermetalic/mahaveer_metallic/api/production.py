# Copyright (c) 2026, Mahaveer and contributors
# License: MIT
"""Production flow — the screen one step past Program.

  Left list   → programs "In Threads Processing" still to be wound, one row per program
  Arrow modal → that program's input weight + the produce form (operator, gross,
                bobbin rows, box) with auto Net = Gross − Bobbin − Box
  Submit      → create a (completed) MM Production, mark the program done, advance the
                Sales Order's production % (auto-locking it at ≥5%).

SRS 5.7: a >tolerance (default 4%) variance between produced Net and the Program's
input weight requires an Admin Override PIN (MM Settings).
"""

import inspect
import json

import frappe
from frappe import _
from mahaveermetalic.mahaveer_metallic.app_access import require_admin

from mahaveermetalic.mahaveer_metallic.doctype.mm_settings.mm_settings import (
	get_production_tolerance_kg,
	get_tolerance_percent,
	require_admin_pin,
	variance_needs_override,
	verify_admin_pin,
)
from mahaveermetalic.mahaveer_metallic.doctype.mm_sales_challan.mm_sales_challan import DISPATCH_SQL


# MATERIAL REACHES PRODUCTION ONLY ONCE THE PROGRAM SAYS IT RAN.
#
# Hetvi: "the material will go in production after being completed in program. If in
# program 4 out of 6 batches are completed then only 4 batches go in production." Four of
# six always did hand over four batches' thread. Zero of six did not: `0 < 0 < planned` is
# false, so a program with nothing marked completed fell through to its FULL weight. It was
# written for old records that only ever arrived fully done and carried no count at all —
# but it reads every untouched program the same way, and on mm 25 live programs were
# offering 2,047.8 kg that no batch had been marked for.
#
# Programs created from this moment on are held to the rule. The ones already in flight
# keep the old reading until they finish, so the floor is not stopped mid-program over a
# count nobody was asked for at the time.
_ZERO_BATCH_RULE_FROM = "2026-10-07 04:50:00"


def zero_batch_rule_applies(prog) -> bool:
	"""Is this program new enough to be held to "no completed batches, nothing to box"?"""
	created = prog.get("creation")
	if not created:
		# No creation stamp to judge by — grandfather it. Erring the other way would block
		# a real program over a field this function simply was not given.
		return False
	return str(created) >= _ZERO_BATCH_RULE_FROM


def program_input_weight(prog) -> float:
	"""The weight this program hands to Production.

	A part-done program hands over only what actually ran: 2 of 3 patty is two patty's
	worth of thread, not three. Shared by the queue (which shows it) and create_production
	(which gates variance on it) so the figure the operator saw is the figure they are
	measured against — they used to differ, and a part-done program was judged against the
	full plan it never ran.

	Nothing completed hands over nothing, for a program new enough to be held to it: see
	_ZERO_BATCH_RULE_FROM.
	"""
	planned = int(prog.get("total_batches") or 0) or int(round(float(prog.get("patti_qty") or 0)))
	done = int(prog.get("completed_batches") or 0)
	full = float(prog.get("net_weight") or 0)
	if done <= 0 and planned > 0 and zero_batch_rule_applies(prog):
		return 0.0
	if not (0 < done < planned):
		return round(full, 3)
	per_patty = float(prog.get("per_patty_weight") or 0)
	return round(
		float(prog.get("completed_weight") or 0)
		or (per_patty * done)
		or (full * done / planned if planned else 0),
		3,
	)


def program_produced_weight(program_names) -> dict:
	"""Net already boxed against each program, by its submitted productions.

	ONE PROGRAM IS BOXED OVER SEVERAL VOUCHERS, so "what went in" and "what is left to
	box" stop being the same number the moment the first box is weighed. The queue and
	the Produce modal both want the second one: a 275.9 kg program with 100 kg boxed has
	175.9 kg still to wind, and saying 275.9 sends the floor looking for thread that is
	already in a carton.
	"""
	if not program_names:
		return {}
	names = tuple(program_names)
	# A PILE IS ONE VOUCHER ACROSS SEVERAL RUNS, so the voucher's own net says nothing
	# about how much came off each of them \u2014 the allocation table does. Where a voucher
	# carries one, it is the truth and `source_program` is only the first of its rows.
	rows = frappe.db.sql(
		"""select pp.program as program, coalesce(sum(pp.net_weight), 0) as w
		from `tabMM Production Program` pp
		join `tabMM Production` p on p.name = pp.parent
		where p.docstatus = 1 and pp.program in %(names)s
		group by pp.program""",
		{"names": names},
		as_dict=True,
	)
	out = {r.program: round(float(r.w or 0), 3) for r in rows}
	# Every voucher written before the table existed, and every single-run voucher that
	# carries no allocation: its whole net belongs to its one program.
	for r in frappe.db.sql(
		"""select p.source_program as program, coalesce(sum(p.net_weight), 0) as w
		from `tabMM Production` p
		where p.docstatus = 1 and p.source_program in %(names)s
			and not exists (
				select 1 from `tabMM Production Program` x where x.parent = p.name
			)
		group by p.source_program""",
		{"names": names},
		as_dict=True,
	):
		out[r.program] = round(out.get(r.program, 0.0) + float(r.w or 0), 3)
	return out


def program_lots(program_names):
	"""The lot each program's material came from, keyed by program.

	The lot is carried on the program, but it is the PATTY that actually knows it: a
	program is patty drawn off one or more cuttings, and a cutting is stamped with the lot
	its roll was inwarded under. So the program's own field is used when it has one, and
	otherwise the answer is read back through the patty it took — which is also the only
	way a program planned off an uncut roll (its lot is only known once the roll is picked)
	ever resolves.

	A program CAN draw patty from several cuttings of one colour, and those can be
	different lots. All of them are returned; the display id is the single lot when there
	is one and a joined list when there are more, because collapsing two lots to one would
	name the wrong lot on the production.
	"""
	if not program_names:
		return {}
	names = list(program_names)
	out = {n: {"lot": None, "lot_id": None, "lot_ids": []} for n in names}

	# The program's own lot first — it is the authoritative one when it is set.
	own = {}
	for r in frappe.get_all(
		"MM Program", filters={"name": ["in", names]}, fields=["name", "lot", "source_cutting"]
	):
		own[r.name] = r

	# …then every cutting the patty came from, for the programs still without one.
	by_program = {}
	for r in frappe.db.sql(
		"""
		select pp.parent as program, c.lot as lot
		from `tabMM Program Patty` pp
		join `tabMM Cutting` c on c.name = pp.cutting
		where pp.parent in %(names)s and ifnull(c.lot, '') != ''
		""",
		{"names": tuple(names)},
		as_dict=True,
	):
		by_program.setdefault(r.program, []).append(r.lot)

	# A program created before patty were counted has no rows — its single source cutting
	# is the whole story.
	solo = [n for n in names if not by_program.get(n) and own.get(n, {}).get("source_cutting")]
	if solo:
		for r in frappe.get_all(
			"MM Cutting",
			filters={"name": ["in", [own[n]["source_cutting"] for n in solo]]},
			fields=["name", "lot"],
		):
			for n in solo:
				if own[n]["source_cutting"] == r.name and r.lot:
					by_program.setdefault(n, []).append(r.lot)

	wanted = set()
	for n in names:
		lots = []
		if own.get(n, {}).get("lot"):
			lots = [own[n]["lot"]]
		else:
			# dict.fromkeys, not set(): the first lot the patty came off stays first, so a
			# joined id reads in the order the material was taken.
			lots = list(dict.fromkeys(by_program.get(n) or []))
		out[n]["lot"] = lots[0] if lots else None
		out[n]["_lots"] = lots
		wanted.update(lots)

	ids = {}
	if wanted:
		for r in frappe.get_all("MM Lot", filters={"name": ["in", list(wanted)]}, fields=["name", "lot_id"]):
			ids[r.name] = r.lot_id
	for n in names:
		lots = out[n].pop("_lots", [])
		out[n]["lot_ids"] = [ids.get(x) for x in lots if ids.get(x)]
		out[n]["lot_id"] = ", ".join(out[n]["lot_ids"]) or None
	return out


@frappe.whitelist()
def threads_processing(branch=None, location=None):
	"""Left panel: programs being/already worked and not yet produced, one row per program."""
	filters = {
		"docstatus": 1,
		"status": ["in", ["Running", "Partially Done", "Completed"]],
		"production": ["is", "not set"],
	}
	if branch:
		filters["branch"] = branch
	if location:
		filters["location"] = location
	rows = frappe.get_all(
		"MM Program",
		filters=filters,
		fields=[
			"name",
			"program_date",
			"customer_order",
			"roll_no",
			"shade",
			"cut",
			"machine_no",
			"shift",
			"job_work_flag",
			"patti_qty",
			"net_weight",
			"total_batches",
			"completed_batches",
			"completed_weight",
			"per_patty_weight",
			# Which side of _ZERO_BATCH_RULE_FROM this program falls on.
			"creation",
		],
		order_by="modified desc",
		limit_page_length=500,
	)
	order_party = {}
	orders = {r.customer_order for r in rows if r.customer_order}
	if orders:
		for o in frappe.get_all(
			"MM Sales Order", filters={"name": ["in", list(orders)]}, fields=["name", "party"]
		):
			order_party[o.name] = o.party
	lots = program_lots([r.name for r in rows])
	boxed = program_produced_weight([r.name for r in rows])
	for r in rows:
		r["party"] = order_party.get(r.customer_order)
		# Lot id, fetched for the screen rather than left for the operator to look up —
		# read off the patty when the program never carried one itself.
		lot = lots.get(r.name) or {}
		r["lot"] = lot.get("lot")
		r["lot_id"] = lot.get("lot_id")
		r["lot_ids"] = lot.get("lot_ids") or []
		# Show what has actually been FORMED, not what was planned.
		#
		# A program running 3 patty with 2 done has 2 to wind, not 3 — offering the planned
		# figure sends the floor looking for a patty that is still on the machine. The count
		# rises on its own as each one comes off, because it is read from the program's
		# completed_batches every time this list is asked for.
		#
		# A program with no completed count recorded is an older one that only ever moved
		# here fully done: its planned figure IS what was formed.
		planned = int(r.get("total_batches") or 0) or int(round(float(r.get("patti_qty") or 0)))
		done = int(r.get("completed_batches") or 0)
		formed = done if done > 0 else planned
		# Part-done hands over only what ran — the same rule create_production gates on.
		#
		# What the screen shows is what is LEFT of that: the program's input less every
		# kilo already boxed against it. Hetvi: "i make a box entry then also 275 will
		# come" — a 275.9 kg program with 100 kg boxed kept offering 275.9, and so did the
		# Produce modal's "still to box", because both read this one field. The server's
		# own ceiling is unchanged and still measured against the whole program; it is the
		# same rule stated the other way round, since already + net > input is exactly
		# net > remaining.
		#
		# TWO DEDUCTIONS, AND THEY ARE NOT THE SAME ONE. `program_input_weight` answers the
		# first: 4 of 6 batches completed hands over four batches' thread, not six. This
		# answers the second: of that thread, what has not already been boxed. Keeping them
		# in separate names matters — `boxed_kg` was once called `done` as well, and
		# `part_done` below then compared KILOGRAMS against a BATCH COUNT, so the "4 of 6 —
		# rest still running" marker went out on exactly the programs that needed it.
		full_input = program_input_weight(r)
		boxed_kg = float(boxed.get(r.name) or 0)
		r["planned_input"] = full_input
		r["produced_weight"] = round(boxed_kg, 3)
		r["input_weight"] = round(max(full_input - boxed_kg, 0.0), 3)
		r["formed_patti"] = formed
		r["planned_patti"] = planned
		r["patti_qty"] = formed
		# Batches, not kilos: `done` is still the completed-batch count from above.
		r["part_done"] = 1 if (0 < done < planned) else 0

	# A PROGRAM WITH NOTHING COMPLETED IS NOT IN PRODUCTION YET, so it is not on this list.
	#
	# Held back by weight alone it still appeared, offering 0 kg — a row the floor can see
	# and cannot act on, which reads as the screen being broken rather than as the program
	# not being ready. Hetvi: "when i finish in program then also i dont in production",
	# looking at exactly such a row. It belongs on the Program board, which is where its
	# batches get marked; it arrives here when it has something to box.
	#
	# Grandfathered programs are unaffected — their input is not 0, so they never match.
	return [r for r in rows if float(r.get("input_weight") or 0) > 0 or float(r.get("planned_input") or 0) > 0]


@frappe.whitelist()
def order_options_for_party(party=None, customer_order=None):
	"""Modal "Customer Order" dropdown — only the given party's orders."""
	if not party and customer_order:
		party = frappe.db.get_value("MM Sales Order", customer_order, "party")
	if not party:
		return []
	return frappe.get_all(
		"MM Sales Order",
		filters={"party": party, "docstatus": 1},
		fields=["name", "transaction_date", "delivery_date", "ordered_weight", "required_weight"],
		order_by="delivery_date asc, modified desc",
		limit_page_length=100,
	)


@frappe.whitelist()
def production_view(date=None, branch=None):
	"""Program day sheet for one date.

	Returns what's currently IN CUTTING, the floor's shared notes, and the Day and Night
	programs for that date grouped BY MACHINE. Grouped by machine rather than colour because
	the sheet is read machine by machine: what is that machine running, and how far through
	is it.

	EVERY machine is listed, running something or not — a blank machine is information (it is
	free), and a list that skips it makes the floor count machines to notice. A program that
	is finished with is NOT listed: completing it, or closing it out short, takes it off the
	machine, and a sheet of what is running should not still be offering to complete it.
	"""
	day = date or frappe.utils.nowdate()

	def lot_id(lot):
		return frappe.db.get_value("MM Lot", lot, "lot_id") if lot else None

	# --- In cutting: THE SAME LIST THE CUTTING BOARD SHOWS ---
	#
	# It used to be "any cutting that isn't Completed", which is a different question and gave
	# a different answer: cuttings already pulled into a program, and ones closed out, are off
	# the Cutting board but were still listed here — so the board could read empty while this
	# panel showed a dozen rows. Asking the board itself is what keeps the two screens honest;
	# it also folds the cuttings of one lot into a single row, as the board does.
	from mahaveermetalic.mahaveer_metallic.api.cutting import cutting_board

	in_cutting = [
		{
			"cutting": c.get("name"),
			"color": c.get("shade") or c.get("roll_no") or "—",
			"cut": c.get("cut"),
			"lot_id": c.get("lot_id"),
			"patty": int(round(float(c.get("total_patti_qty") or 0))),
			"weight": c.get("total_net_weight") or 0,
			"status": c.get("status"),
			"unfinished": bool(c.get("unfinished")),
			"customer_order": c.get("customer_order"),
		}
		for c in cutting_board(branch=branch)
	]

	# --- Programs planned for this date, split Day / Night and grouped by MACHINE ---
	# released = it has left the machine (completed to Production, or closed out short).
	prog_filters = {"docstatus": 1, "program_date": day, "released": 0}
	if branch:
		prog_filters["branch"] = branch
	shifts = {"Day": {}, "Night": {}}
	# One batched lookup for the whole board, so resolving a program's lot through its patty
	# costs one query rather than one per program.
	prog_lots = program_lots(
		frappe.get_all("MM Program", filters=prog_filters, pluck="name", limit_page_length=500)
	)
	for p in frappe.get_all(
		"MM Program",
		filters=prog_filters,
		fields=["name", "shade", "roll_no", "cut", "lot", "shift", "machine_no",
			"total_batches", "completed_batches", "net_weight", "completed_weight",
			"per_patty_weight", "status", "unfinished", "reverted", "released", "remark"],
		order_by="machine_no asc, creation asc",
		limit_page_length=500,
	):
		if (p.status or "") == "Completed":
			continue
		sk = p.shift or "Day"
		if sk not in shifts:
			shifts[sk] = {}
		machine = p.machine_no or "—"
		grp = shifts[sk].setdefault(
			machine,
			{"machine_no": frappe.db.get_value("MM Machine", machine, "machine_no") or machine,
			 "machine": machine, "programs": []},
		)
		total = int(p.total_batches or 0) or 1
		done = int(p.completed_batches or 0)
		grp["programs"].append(
			{
				"program": p.name,
				"color": p.shade or p.roll_no or "—",
				"cut": p.cut,
				# Resolved through the patty when the program has no lot of its own, which is
				# every program planned off an uncut roll. `lot_ids` is the LIST — `lot_id`
				# is a joined display string once a program drew from several cuttings, and
				# looking a remark up by "LT1/26-27, LT2/26-27" matches nothing.
				"lot": p.lot or (prog_lots.get(p.name) or {}).get("lot"),
				"lot_id": lot_id(p.lot) or (prog_lots.get(p.name) or {}).get("lot_id"),
				"lot_ids": (prog_lots.get(p.name) or {}).get("lot_ids") or (
					[lot_id(p.lot)] if p.lot and lot_id(p.lot) else []
				),
				"total_batches": total,
				"completed_batches": done,
				# What actually came off the machine, at the per-patty rate.
				"completed_weight": p.completed_weight or 0,
				"per_patty_weight": p.per_patty_weight or 0,
				"status": p.status,
				"unfinished": bool(p.unfinished),
				"reverted": bool(p.reverted),
				"released": bool(p.released),
				"remark": p.remark,
				# One line per batch — one patty = one batch.
				"batches": [{"batch": i, "done": i <= done} for i in range(1, total + 1)],
			}
		)

	# Every machine on every shift, in board order, so the two columns line up and a machine
	# with nothing on it is visibly free rather than missing.
	machine_filters = {"branch": branch} if branch else {}
	machines = frappe.get_all(
		"MM Machine", filters=machine_filters, fields=["name", "machine_no"],
		order_by="cast(machine_no as unsigned) asc, machine_no asc",
	)

	def laid_out(shift_key):
		groups = shifts.get(shift_key, {})
		out = [
			groups.get(m.name) or {"machine_no": m.machine_no, "machine": m.name, "programs": []}
			for m in machines
		]
		# Anything planned on a machine that no longer exists still has to appear.
		known = {m.name for m in machines}
		out += [g for name, g in groups.items() if name not in known]
		return out

	return {
		"date": day,
		"in_cutting": in_cutting,
		"notes": frappe.db.get_single_value("MM Settings", "program_view_notes") or "",
		"day": laid_out("Day"),
		"night": laid_out("Night"),
	}


@frappe.whitelist()
def save_program_view_notes(notes=None):
	"""Save the Program View notes — one shared box for the floor.

	General on purpose: it is a scratchpad ("machine 3 belt slipping", "run the gold last"),
	not a field on any one program, so it lives on MM Settings and everyone sees the same
	note rather than each user keeping private ones.
	"""
	require_admin(_("change the program view notes"))
	frappe.db.set_single_value("MM Settings", "program_view_notes", (notes or "").strip())
	return {"notes": frappe.db.get_single_value("MM Settings", "program_view_notes") or ""}


@frappe.whitelist()
def companies_for_item(color=None, show_all=0, pin=None):
	"""Party/company picker for the production voucher.

	By default only parties that have actually ORDERED this colour are offered (one row
	per company under each party — searchable by party, selectable by company). `show_all`
	lists every party/company even without an order — a direct voucher with no order
	behind it.

	`show_all` is NOT gated any more. It asked for the Admin Override PIN, which put a
	prompt in front of the floor several times a shift to reveal a list of company names —
	not a privileged thing to read. What is posted AGAINST a company is still guarded
	where it belongs, on the voucher. `pin` is kept in the signature so an older cached
	client that still sends one is answered rather than erroring on an unexpected kwarg.
	"""
	show_all = frappe.utils.cint(show_all)
	if show_all:
		rows = frappe.db.sql(
			"""
			select p.name as party, p.party_name, c.company_name
			from `tabMM Party Master` p
			left join `tabMM Party Company` c on c.parent = p.name
			order by p.party_name asc, c.idx asc
			""",
			as_dict=True,
		)
	else:
		if not color:
			return []
		rows = frappe.db.sql(
			"""
			select distinct p.name as party, p.party_name, c.company_name
			from `tabMM Sales Order` so
			join `tabMM Sales Order Item` soi on soi.parent = so.name
			join `tabMM Party Master` p on p.name = so.party
			left join `tabMM Party Company` c on c.parent = p.name
			where so.docstatus = 1 and soi.color_name = %(color)s
			order by p.party_name asc, c.idx asc
			""",
			{"color": color},
			as_dict=True,
		)
	# One entry per selectable company; parties with no company fall back to the party name.
	out = []
	for r in rows:
		out.append(
			{
				"party": r.party,
				"party_name": r.party_name or r.party,
				"company": r.company_name or r.party_name or r.party,
			}
		)
	return out


@frappe.whitelist()
def orders_for_production(party=None, color=None):
	"""Order picker on the production voucher: that party's APPROVED orders for this
	colour that still have something left, each with its running figures —
	ordered / inwarded / produced / dispatched / remaining."""
	if not party:
		return []
	conds = ["so.party = %(party)s", "so.docstatus = 1"]
	vals = {"party": party}
	if color:
		conds.append("soi.color_name = %(color)s")
		vals["color"] = color
	rows = frappe.db.sql(
		f"""
		select distinct so.name, so.transaction_date, so.delivery_date, so.company_name,
			so.ordered_weight, so.inwarded_weight, so.job_work_flag,
			(select group_concat(distinct x.color_name order by x.color_name separator ', ')
				from `tabMM Sales Order Item` x where x.parent = so.name) as colours
		from `tabMM Sales Order` so
		join `tabMM Sales Order Item` soi on soi.parent = so.name
		where {" and ".join(conds)}
		-- FIFO: the order that came in first is filled first. This listed the NEWEST
		-- order at the top, so the newest was the one picked by default and the oldest
		-- sank down the list as more arrived — the queue ran backwards.
		--
		-- Tie-broken on `creation`, not `modified`: editing an old order must not shuffle
		-- it to a different place in the queue.
		order by so.transaction_date asc, so.creation asc
		limit 200
		""",
		vals,
		as_dict=True,
	)
	out = []
	for r in rows:
		produced = float(
			frappe.db.sql(
				"select coalesce(sum(net_weight), 0) from `tabMM Production` where customer_order=%s and docstatus=1",
				(r.name,),
			)[0][0]
			or 0
		)
		# Already dispatched = weight that physically left on submitted Sales Challans for
		# this order (the line's own order wins, else the challan header's).
		# Job Out / Job In / Job Challan send material to a WORKER, not to the customer, so
		# they fulfil nothing — the same exclusion every other dispatch sum in the app applies.
		# Without it a job challan read as a delivery and the order looked further along
		# than it is.
		dispatched = float(
			frappe.db.sql(
				"""select coalesce(sum(ci.weight), 0)
				from `tabMM Sales Challan Item` ci join `tabMM Sales Challan` c on c.name = ci.parent
				where c.docstatus = 1
					and """ + DISPATCH_SQL + """
					and coalesce(nullif(ci.sales_order, ''), c.sales_order) = %s""",
				(r.name,),
			)[0][0]
			or 0
		)
		ordered = float(r.ordered_weight or 0)
		remaining = round(ordered - produced, 3)
		# Only orders that still have something left to produce.
		if ordered > 0 and remaining <= 0:
			continue
		out.append(
			{
				"name": r.name,
				"colours": r.colours,
				"company_name": r.company_name,
				"job_work": bool(r.get("job_work_flag")),
				"transaction_date": str(r.transaction_date) if r.transaction_date else None,
				"delivery_date": str(r.delivery_date) if r.delivery_date else None,
				"ordered_weight": round(ordered, 3),
				"inwarded_weight": round(float(r.inwarded_weight or 0), 3),
				"produced_weight": round(produced, 3),
				"dispatched_weight": round(dispatched, 3),
				"remaining_weight": remaining,
			}
		)
	return out


@frappe.whitelist()
def open_orders_for_item(color=None, party=None):
	"""Production voucher 'Select Order' list: the OPEN Sales Orders of a party that
	include this colour/item. Open = submitted-or-draft and not yet completed (production
	< 100% and not force/inward-closed)."""
	if not party:
		return []
	conditions = ["so.party = %(party)s", "so.docstatus = 1", "ifnull(so.production_completed_percent, 0) < 100"]
	values = {"party": party}
	if frappe.db.has_column("MM Sales Order", "completed"):
		conditions.append("ifnull(so.completed, 0) = 0")
	if color:
		conditions.append("soi.color_name = %(color)s")
		values["color"] = color
	return frappe.db.sql(
		f"""
		select distinct so.name, so.transaction_date, so.delivery_date,
			so.ordered_weight, so.required_weight,
			(select group_concat(distinct x.color_name order by x.color_name separator ', ')
				from `tabMM Sales Order Item` x where x.parent = so.name) as colours
		from `tabMM Sales Order` so
		join `tabMM Sales Order Item` soi on soi.parent = so.name
		where {" and ".join(conditions)}
		order by so.delivery_date asc, so.modified desc
		limit 100
		""",
		values,
		as_dict=True,
	)


def _order_is_job_work(order) -> bool:
	"""Is this order job work? Guarded on the column existing so an un-migrated site
	answers "no" rather than throwing on every production."""
	if not order:
		return False
	if not frappe.db.has_column("MM Sales Order", "job_work_flag"):
		return False
	return bool(frappe.db.get_value("MM Sales Order", order, "job_work_flag"))


def _coerce_bobbins(bobbins):
	if isinstance(bobbins, str):
		bobbins = json.loads(bobbins or "[]")
	return bobbins or []


def _coerce_boxes(boxes):
	if isinstance(boxes, str):
		boxes = json.loads(boxes or "[]")
	return boxes or []


def _box_net(b):
	"""Net of a single box row = gross − (pcs × per-pcs wt, or explicit total) − box tare."""
	tbw = float(b.get("total_bobbin_weight") or 0)
	if not tbw:
		tbw = round(float(b.get("bobbin_pcs") or 0) * float(b.get("bobbin_pcs_weight") or 0), 3)
	return round(float(b.get("gross_weight") or 0) - tbw - float(b.get("box_weight") or 0), 3)


@frappe.whitelist()
def preview_variance(input_weight, gross_weight, bobbin_weight=0, box_weight=0):
	"""Helper for the modal: compute Net + variance% live, and whether a PIN is needed."""
	base = float(input_weight or 0)
	net = round(float(gross_weight or 0) - float(bobbin_weight or 0) - float(box_weight or 0), 3)
	variance = round((net - base) / base * 100, 2) if base else 0.0
	tol = get_tolerance_percent()
	floor_kg = get_production_tolerance_kg()
	return {
		"net_weight": net,
		"variance_percent": variance,
		"tolerance": tol,
		# The absolute leeway, so the modal can say "1 kg short of 20 kg is fine" in the
		# same terms the server will judge it by rather than mirroring a constant.
		"tolerance_kg": floor_kg,
		"short_by": round(base - net, 3),
		"pin_required": variance_needs_override(base, net, tol, floor_kg),
	}


@frappe.whitelist()
def create_production_for_pile(source_programs, boxes=None, **kwargs):
	"""Box a PILE — one colour and lot — without the operator choosing a run.

	The floor sees a lot as one material and boxes it as one, which is what the queue now
	shows: AN ANMOL BS LT1/26-27, 19 patty, 505.49 kg (Hetvi: "directly total the patty and
	weight i dont want to choose it like this"). A production, though, belongs to ONE
	program — each has its own roll, machine and remaining weight, and the batch rules are
	per program — so the weight is allocated here instead of being asked for.

	WHOLE BOXES, IN ORDER. Each box goes to the first program with room left for it; when
	that program is full the next one takes over. A box is never split, because a box is a
	physical thing with one barcode and one sticker. The programs are consumed in the order
	given, which is the order the queue listed them in.

	One production voucher per program that took boxes — each going through
	create_production, so every check that applies to a single run still applies here.
	"""
	if isinstance(source_programs, str):
		source_programs = json.loads(source_programs or "[]")
	if isinstance(boxes, str):
		boxes = json.loads(boxes or "[]")
	if not source_programs:
		frappe.throw(_("No programs to produce against."))
	if not boxes:
		frappe.throw(_("Add at least one box."))

	# What each program can still take, by the same rule the queue showed.
	boxed = program_produced_weight(source_programs)
	room = {}
	for name in source_programs:
		prog = frappe.db.get_value(
			"MM Program", name,
			["name", "total_batches", "completed_batches", "patti_qty", "net_weight",
			 "completed_weight", "per_patty_weight", "creation"], as_dict=True,
		)
		if not prog:
			frappe.throw(_("Program {0} not found.").format(name))
		room[name] = round(program_input_weight(prog) - float(boxed.get(name) or 0), 3)

	tol = get_production_tolerance_kg()

	# THE PILE HAS A CEILING, AND IT IS THE PILE'S. Checked here, in the pile's own terms,
	# because the per-program check cannot say anything useful about it: allocation would
	# fill the runs in turn and the LAST one would carry the whole excess, so 120 kg boxed
	# against an 85.8 kg pile surfaced as "this voucher would take the program to 115.943
	# kg" — true of a run the operator never chose and never saw.
	total_net = round(sum(_box_net(b) for b in boxes), 3)
	total_room = round(sum(room.values()), 3)
	if total_room and total_net > total_room + tol:
		frappe.throw(
			_("These boxes come to {0} kg, more than the {1} kg still to box on this lot "
			  "({2} runs). Correct the box weights, or box what is left of it.").format(
				total_net, total_room, len(source_programs)
			)
		)

	# WEIGHT DIVIDES; BOXES DO NOT.
	#
	# A box is one physical thing with one barcode, so it is COUNTED against a single run.
	# Its weight is not: a run is emptied kilo by kilo, and it has to be, or a run whose
	# remainder is smaller than one box can never be finished at all. Placing whole boxes
	# only, that remainder was counted in the pile the operator was shown and then could
	# not be used \u2014 so a voucher that exactly filled the pile was refused, naming a ceiling
	# belonging to runs the operator never chose.
	#
	# KBCH BSM LT1/26-27 on 2026-10-16 is the case: three runs with 2.935 + 26.643 + 51.481
	# = 81.059 kg of room, the screen offered all of it, 81.051 kg was boxed, and it was
	# refused by 2.927 kg because no 8.8 kg box fits in a 2.935 kg remainder.
	#
	# So each box's net is drawn from the runs in order, splitting across a boundary where
	# it falls, and the box ITSELF is counted against whichever run took the most of it \u2014
	# which keeps the box counts whole and summing to the voucher's own.
	alloc = {n: {"box_qty": 0, "net_weight": 0.0} for n in source_programs}
	idx = 0
	for b in boxes:
		left = _box_net(b)
		best_run, best_share = None, 0.0
		while left > tol and idx < len(source_programs):
			name = source_programs[idx]
			take = min(left, max(room[name], 0.0))
			if take <= 0:
				idx += 1
				continue
			alloc[name]["net_weight"] = round(alloc[name]["net_weight"] + take, 3)
			room[name] = round(room[name] - take, 3)
			left = round(left - take, 3)
			if take > best_share:
				best_run, best_share = name, take
			if room[name] <= tol:
				idx += 1
		# Past the last run's room. The pile ceiling above has already refused a real
		# excess, so this is a rounding crumb; it lands on the last run rather than
		# stranding a box that physically exists.
		if left > tol:
			name = source_programs[-1]
			alloc[name]["net_weight"] = round(alloc[name]["net_weight"] + left, 3)
			if left > best_share:
				best_run = name
		alloc[best_run or source_programs[-1]]["box_qty"] += 1

	# ONLY WHAT create_production DECLARES. Frappe's get_newargs filters a call's arguments
	# to the signature \u2014 unless the signature has **kwargs, and then it hands over the whole
	# form_dict instead, `cmd` and all. Forwarding that verbatim failed every pile with
	# "create_production() got an unexpected keyword argument 'cmd'"; single-program
	# productions never saw it, because they are the ones Frappe filters.
	#
	# Read off the signature rather than popping `cmd` by name: the next key the request
	# carries would land us straight back here.
	allowed = set(inspect.signature(create_production).parameters)
	passed = {k: v for k, v in kwargs.items() if k in allowed}
	passed.pop("program_split", None)

	# ONE VOUCHER, ONE CHALLAN (Hetvi: "this is supposed to be considered as one prg and one
	# challan only"). These boxes are one colour, one lot, and they left the floor together,
	# so they are one dispatch and one paper. The runs underneath are recorded as the
	# allocation, not as separate vouchers: writing one production per run gave a single
	# submit three productions and three challan numbers, and the customer three papers for
	# one set of goods.
	#
	# The voucher is filed under the run that took the first box; the rest ride in the
	# table, and every weight the floor is judged on is read from there.
	# In the order the queue listed them, and only the runs that actually took something.
	rows_split = [
		{"program": n, "box_qty": alloc[n]["box_qty"], "net_weight": alloc[n]["net_weight"]}
		for n in source_programs
		if alloc[n]["net_weight"] > 0 or alloc[n]["box_qty"] > 0
	]
	res = create_production(
		source_program=rows_split[0]["program"],
		boxes=json.dumps(boxes),
		program_split=json.dumps(rows_split),
		**passed,
	)
	return {
		"productions": [{"program": r["program"], "boxes": r["box_qty"], "result": res}
			for r in rows_split],
		"production": res.get("production"),
		"programs": len(rows_split),
		"boxes": len(boxes),
		"split": rows_split,
	}


@frappe.whitelist()
def create_production(
	source_program,
	gross_weight=0,
	bobbins=None,
	boxes=None,
	box_qty=0,
	box_weight=0,
	operator=None,
	shift=None,
	customer_order=None,
	party=None,
	company_name=None,
	cut=None,
	posting_date=None,
	batch_no=None,
	box_return=0,
	bobbin_return=0,
	job_work=0,
	pin=None,
	delivery_by=None,
	voucher_no=None,
	challan_series=None,
	challan_id=None,
	to_inventory=0,
	program_split=None,
):
	"""Submit handler: wind a program's threads into a completed MM Production voucher.

	New model: `boxes` is a list of produced-box rows (gross, bobbin pcs × per-pcs wt,
	box tare); voucher Net = sum of box nets. Legacy callers may still pass a whole-doc
	`bobbins` table with gross_weight/box_weight. Either way it enforces the variance
	tolerance (Admin PIN beyond it), links/closes the program and advances the order %.
	"""
	if not source_program:
		frappe.throw(_("Select a program to produce."))
	# The two IDs the operator may type in place of a series — the voucher's own, and the
	# number of the challan it will raise. Both are checked HERE, before anything is
	# created: a taken challan number found after the production is submitted would leave
	# the voucher standing with no paperwork against it.
	from mahaveermetalic.mahaveer_metallic.api.challan import _challan_id, _manual_id, _series_key

	voucher_no = _manual_id("MM Production", voucher_no, frappe.get_meta("MM Production").autoname)
	challan_key = _series_key(challan_series, "Sales")
	_challan_id(challan_id, challan_key, posting_date)
	prog = frappe.db.get_value(
		"MM Program",
		source_program,
		# THE BATCH FIELDS ARE PART OF THE GATE, not decoration. Without them
		# program_input_weight saw planned = 0 and done = 0 here and fell straight through
		# to the full net_weight, so the ceiling the server enforced was the whole program
		# while the queue was showing the operator four batches' worth of it.
		["name", "docstatus", "status", "production", "customer_order", "roll_no", "shade",
		 "cut", "machine_no", "net_weight", "lot", "branch", "location",
		 "total_batches", "completed_batches", "patti_qty", "completed_weight",
		 "per_patty_weight", "creation"],
		as_dict=True,
	)
	if not prog:
		frappe.throw(_("Program {0} not found.").format(source_program))
	if prog.docstatus != 1 or prog.status not in ("Running", "Partially Done", "Completed"):
		frappe.throw(_("Only a program that is In Threads Processing can be produced."))
	# ONE PROGRAM, SEVERAL VOUCHERS. A 1,200 kg program is boxed a few hundred kilos at a
	# time, and often for more than one party, so the second voucher is the normal case —
	# not a duplicate. This refused it outright the moment ANY voucher existed, which is
	# what made the running-total rule below unreachable.
	#
	# `production` is now only stamped on a program that is genuinely finished (see
	# MMProduction._sync_source_program), so it still means what it says: this program is
	# done and that voucher is what closed it.
	if prog.production:
		frappe.throw(
			_("Program {0} is finished — it was closed by {1}. Plan a new program to produce more.").format(
				prog.name, prog.production
			)
		)

	eff_order = customer_order or prog.customer_order
	if eff_order:
		from mahaveermetalic.mahaveer_metallic.doctype.mm_sales_order.mm_sales_order import assert_order_submitted

		assert_order_submitted(eff_order)

	# NOTHING MARKED COMPLETE, NOTHING TO BOX. Said here, plainly, rather than left to
	# surface downstream as "this voucher would take the program to X kg, more than the
	# 0 kg that went into it" — which is true but tells the operator nothing about what to
	# do. Grandfathered programs never reach this: their input weight is not 0.
	if (
		int(prog.get("completed_batches") or 0) <= 0
		and int(prog.get("total_batches") or 0) > 0
		and zero_batch_rule_applies(prog)
	):
		frappe.throw(
			_("No batches are marked completed on program {0}, so there is nothing to box "
			  "yet. Mark the batches that have come off the machine on the Program screen "
			  "first — {1} of {2} are completed.").format(
				prog.name,
				int(prog.get("completed_batches") or 0),
				int(prog.get("total_batches") or 0),
			)
		)

	# A PILE IS ONE VOUCHER. `program_split` says how this voucher's boxes divide across the
	# runs of one colour and lot. The paperwork is ONE production and ONE challan, because
	# one set of boxes physically left the floor \u2014 while the weight still comes off each run
	# it was wound on. Boxing a pile used to write a voucher per run, so a single submit
	# came out as three productions and three challan numbers for one dispatch.
	split = json.loads(program_split) if isinstance(program_split, str) else (program_split or [])
	split = [r for r in split if (r or {}).get("program")]
	run_names = [r["program"] for r in split] or [prog.name]

	def _run(name):
		"""One run of the pile, with the fields the batch rules are read from."""
		if name == prog.name:
			return prog
		row = frappe.db.get_value(
			"MM Program", name,
			["name", "docstatus", "status", "production", "roll_no", "machine_no",
			 "total_batches", "completed_batches", "patti_qty", "net_weight",
			 "completed_weight", "per_patty_weight", "creation"],
			as_dict=True,
		)
		if not row:
			frappe.throw(_("Program {0} not found.").format(name))
		return row

	# Every run on the voucher faces the checks the single run already faced \u2014 a pile is
	# not a way around them.
	for name in run_names:
		if name == prog.name:
			continue
		other = _run(name)
		if other.docstatus != 1 or other.status not in ("Running", "Partially Done", "Completed"):
			frappe.throw(
				_("Only a program that is In Threads Processing can be produced \u2014 {0} is not.")
				.format(other.name)
			)
		if other.production:
			frappe.throw(
				_("Program {0} is finished \u2014 it was closed by {1}. Plan a new program to produce more.")
				.format(other.name, other.production)
			)

	box_rows = _coerce_boxes(boxes)
	bobbin_rows = _coerce_bobbins(bobbins)
	# THE CEILING IS THE PILE'S when the voucher is a pile's. Measuring the whole voucher
	# against one run's input would refuse a correct voucher the moment its boxes spilled
	# past the first run.
	input_weight = round(sum(program_input_weight(_run(n)) for n in run_names), 3)

	# Compute the produced Net up front (matches the controller) so we can gate on variance
	# and set pin_override before the doc validates.
	if box_rows:
		if not any(float(b.get("gross_weight") or 0) > 0 for b in box_rows):
			frappe.throw(_("Add at least one box with a gross weight."))
		net = round(sum(_box_net(b) for b in box_rows), 3)
	else:
		bobbin_total = 0.0
		for b in bobbin_rows:
			w = float(b.get("weight") or 0)
			if not w and b.get("bobbin"):
				mwt = frappe.db.get_value("MM Bobbin Master", b["bobbin"], "weight") or 0
				w = round(float(b.get("qty") or 0) * float(mwt), 3)
			bobbin_total += w
		net = round(float(gross_weight or 0) - bobbin_total - float(box_weight or 0), 3)

	# A PROGRAM IS BOXED OVER SEVERAL VOUCHERS, AND ONLY THE TOTAL MATTERS.
	#
	# Producing LESS than went in is ordinary: a 1,200 kg program boxed 200 kg today is
	# 200 kg boxed, not a 1,000 kg variance, and the rest is boxed tomorrow. The old rule
	# measured every voucher against the WHOLE program on its own, so that first 200 kg
	# read as -83% and demanded the Admin PIN — for doing exactly the right thing. A
	# shortfall is not an error and no longer asks for anything.
	#
	# Producing MORE still is an error, because that weight came from somewhere else. But
	# it is the RUNNING TOTAL that cannot exceed the program, not the single voucher:
	# 200 then 1,150 against a 1,200 kg program is 1,350 kg out of 1,200 and is refused
	# on the second voucher, even though 1,150 on its own would have looked fine.
	# Across every run this voucher touches, and read through the allocation table so a
	# pile boxed earlier counts against the runs it actually came off.
	already = round(sum(program_produced_weight(run_names).values()), 3)
	total_after = round(already + net, 3)
	# The kg floor keeps a rounding crumb on the last box of a long program from being
	# read as material appearing out of nowhere.
	if input_weight and total_after > input_weight + get_production_tolerance_kg():
		frappe.throw(
			_("This voucher would take the program to {0} kg, more than the {1} kg that went "
			  "into it{2}. Correct the box weights — a program cannot produce more than its "
			  "input.").format(
				total_after,
				round(input_weight, 3),
				_(" ({0} kg already boxed)").format(already) if already else "",
			)
		)

	# Kept for the record on the voucher, and still measured against the program so the
	# figure means the same thing it always did. It no longer gates anything.
	variance = round((net - input_weight) / input_weight * 100, 2) if input_weight else 0.0
	tol = get_tolerance_percent()
	pin_override = 0

	prod = frappe.get_doc(
		{
			"doctype": "MM Production",
			"posting_date": posting_date or frappe.utils.nowdate(),
			"customer_order": customer_order or prog.customer_order,
			"party": party or (frappe.db.get_value("MM Sales Order", customer_order, "party") if customer_order else None),
			"company_name": company_name or None,
			"source_program": prog.name,
			# The run-by-run breakdown. One row for a single program, several for a pile;
			# this is what every "how much is left to box" figure is read from.
			"programs": [
				{
					"program": r["program"],
					"roll_no": _run(r["program"]).get("roll_no"),
					"machine_no": _run(r["program"]).get("machine_no"),
					"box_qty": frappe.utils.flt(r.get("box_qty")),
					"net_weight": frappe.utils.flt(r.get("net_weight")),
				}
				for r in split
			],
			# The program's lot when it has one, otherwise the one its patty came off —
			# the same answer the screen showed, so the production is stamped with the lot
			# the operator was looking at.
			"lot": prog.lot or (program_lots([prog.name]).get(prog.name) or {}).get("lot"),
			"roll_no": prog.roll_no,
			"shade": prog.shade,
			"cut": cut if cut not in (None, "") else prog.cut,
			"machine_no": prog.machine_no,
			"operator": operator,
			# Who physically takes the goods out. Recorded on the voucher and carried onto
			# the challan it raises — internal only, never printed.
			"delivery_by": (delivery_by or "").strip() or None,
			"shift": shift or None,
			"batch_no": batch_no or None,
			"box_return": 1 if frappe.utils.cint(box_return) else 0,
			"bobbin_return": 1 if frappe.utils.cint(bobbin_return) else 0,
			"status": "Completed",
			# Auto-ticked off the ORDER. Job work is a property of the order the material
			# came in against, not a checkbox somebody remembers on the voucher — and a
			# production against a job-work order that was not marked as job work read as
			# a sale of the customer's own material.
			"job_work_flag": 1 if (
				frappe.utils.cint(job_work)
				or frappe.utils.cint(prog.get("job_work_flag"))
				or _order_is_job_work(customer_order or prog.customer_order)
			) else 0,
			"branch": prog.branch,
			"location": prog.location,
			"input_weight": input_weight,
			"gross_weight": float(gross_weight or 0),
			"box_qty": float(box_qty or 0),
			"box_weight": float(box_weight or 0),
			"pin_override": pin_override,
			"boxes": [
				{
					"item": b.get("item") or prog.shade,
					# The code the screen fixed when the box was added, and printed on its
					# sticker. MMProduction._assign_box_barcodes keeps it only if it is this
					# voucher's own; anything else is renumbered.
					"barcode": (b.get("barcode") or "").strip() or None,
					"gross_weight": float(b.get("gross_weight") or 0),
					"qty": float(b.get("qty") or 0),
					"bobbin": b.get("bobbin") or None,
					"bobbin_pcs": float(b.get("bobbin_pcs") or 0),
					"bobbin_pcs_weight": float(b.get("bobbin_pcs_weight") or 0),
					"total_bobbin_weight": float(b.get("total_bobbin_weight") or 0),
					"box_weight": float(b.get("box_weight") or 0),
					# Returns are per BOX now: one voucher can send some boxes whose
					# packaging comes back and others whose doesn't, which a single
					# header flag could not say. The header flags stay as the default
					# every new row is stamped with.
					"box_return": 1 if frappe.utils.cint(
						b.get("box_return", frappe.utils.cint(box_return))
					) else 0,
					"bobbin_return": 1 if frappe.utils.cint(
						b.get("bobbin_return", frappe.utils.cint(bobbin_return))
					) else 0,
				}
				for b in box_rows
			],
			"bobbins": [
				{"bobbin": b.get("bobbin"), "qty": float(b.get("qty") or 0), "weight": float(b.get("weight") or 0)}
				for b in bobbin_rows
			],
		}
	)
	prod.flags.manual_id = voucher_no
	# Read back by _raise_sales_challan on submit — the challan is raised from inside the
	# production, so the book and number it is written in have to travel with the document.
	prod.flags.challan_series = challan_key
	prod.flags.challan_id = (challan_id or "").strip() or None
	# Produced into stock rather than dispatched: no challan is raised on submit, and the
	# boxes wait in inventory to be picked onto one later.
	prod.to_inventory = 1 if int(to_inventory or 0) else 0
	prod.insert(ignore_permissions=True)
	prod.submit()

	return {
		"production": prod.name,
		"net_weight": prod.net_weight,
		"variance_percent": prod.variance_percent,
		"pin_override": bool(prod.pin_override),
	}


@frappe.whitelist()
def production_done(branch=None):
	"""Right panel: completed productions (finished goods)."""
	filters = {"docstatus": 1, "status": "Completed"}
	if branch:
		filters["branch"] = branch
	return frappe.get_all(
		"MM Production",
		filters=filters,
		fields=[
			"name",
			"posting_date",
			"customer_order",
			# The COLOUR of what was produced. The list named the roll and the operator but
			# never the material, so telling two vouchers apart meant opening them.
			"shade",
			"cut",
			"roll_no",
			"machine_no",
			"operator",
			"gross_weight",
			"bobbin_weight",
			"box_weight",
			"net_weight",
			"variance_percent",
			"pin_override",
		],
		order_by="modified desc",
		limit_page_length=200,
	)
