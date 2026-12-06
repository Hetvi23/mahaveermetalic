# Copyright (c) 2026, Mahaveer and contributors
# License: MIT

import re

import frappe


@frappe.whitelist()
def search_party_with_company(txt: str = "", limit: int = 20):
	"""Search parties by party name or child company name."""
	limit = int(limit or 20)
	txt = (txt or "").strip()
	like = f"%{txt}%"

	# One row per party. The join used to emit a row per COMPANY with no ordering on the
	# child rows, so a party with several companies appeared several times and whichever
	# company the join happened to return first became the one on screen.
	sql = """
		SELECT DISTINCT p.name AS party, p.party_name, p.modified
		FROM `tabMM Party Master` p
		LEFT JOIN `tabMM Party Company` c ON c.parent = p.name
		WHERE (%(txt)s = '' OR p.party_name LIKE %(like)s OR c.company_name LIKE %(like)s)
		ORDER BY p.modified DESC
		LIMIT %(limit)s
	"""
	rows = frappe.db.sql(sql, {"txt": txt, "like": like, "limit": limit}, as_dict=True)
	if not rows:
		return []

	# Which company to show beneath the name.
	#
	# Two answers, and the search decides between them. With nothing typed, it is the
	# FIRST company filed under the party — the order they were entered in the master,
	# which is the one the office treats as primary.
	#
	# But when the operator has typed something, the party is on the list BECAUSE one of
	# its companies matched, and printing the primary one instead answers a question
	# nobody asked: typing "kamal" returned Prem Jariwala and then said "Rajeshree Jari"
	# underneath, so the one company that proved the match was the one company not shown,
	# and the operator could not tell which of a party's firms they had actually found.
	# The matching company wins, still in idx order so a search matching two is stable.
	#
	# Raw SQL for the same reason as companies_for_party: a child-table get_all is refused
	# for restricted roles, and this keeps the row order the master's own.
	first, matched = {}, {}
	for c in frappe.db.sql(
		"""
		select parent, company_name from `tabMM Party Company`
		where parent in %(parents)s and parenttype = 'MM Party Master'
			and ifnull(company_name, '') != ''
		order by parent asc, idx asc
		""",
		{"parents": tuple([r.party for r in rows])},
		as_dict=True,
	):
		first.setdefault(c.parent, c.company_name)
		if txt and txt.lower() in (c.company_name or "").lower():
			matched.setdefault(c.parent, c.company_name)

	for r in rows:
		r["company_name"] = matched.get(r.party) or first.get(r.party)
		r.pop("modified", None)
	return rows


@frappe.whitelist()
def companies_for_party(party: str = ""):
	"""The company names filed under a party, in the order they were entered.

	Raw SQL on purpose. get_all on a child table is refused for roles without blanket
	permissions (the list came back empty and the order form's Company silently never
	filled), and this way the `idx` ordering is the table's own row order with nothing in
	between that could reorder it. The FIRST row is what the order form auto-selects.
	"""
	if not party:
		return []
	return [
		r[0]
		for r in frappe.db.sql(
			"""
			select company_name from `tabMM Party Company`
			where parent = %s and parenttype = 'MM Party Master'
				and ifnull(company_name, '') != ''
			order by idx asc
			""",
			(party,),
		)
	]


@frappe.whitelist()
def party_flags(party: str = "", company: str = ""):
	"""Flags the shop-floor screens need about a party — currently whether their work is
	job work, so Production can tick "Is Job Work?" the moment the party is chosen.

	Accepts a company too, since Production selects the company and derives the party.
	"""
	if company and not party:
		party = frappe.db.get_value(
			"MM Party Company", {"company_name": company, "parenttype": "MM Party Master"}, "parent"
		)
	if not party:
		return {"party": None, "is_job_work": 0}
	return {
		"party": party,
		"is_job_work": frappe.utils.cint(frappe.db.get_value("MM Party Master", party, "is_job_work")),
	}


@frappe.whitelist()
def party_master_list(q: str = "", limit: int = 200):
	"""The Customers master list — searchable by the party AND by the companies under it.

	Hetvi: "in the customer master give option to search by company as well". A customer
	is often known on the floor by the firm they trade as, not by their own name, and the
	list only matched the party name — so searching "LALCHAND JARI" found nothing, though
	LALABHAI is filed right there with that company under him. One box now matches the
	name, the id, the mobile number or any of the party's companies, and every row carries
	its companies so it is plain which one matched.

	Goes through get_list, so the list is still exactly what the user may read.
	"""
	q = (q or "").strip()
	or_filters = None
	if q:
		like = f"%{q}%"
		or_filters = [
			["MM Party Master", "party_name", "like", like],
			["MM Party Master", "name", "like", like],
			["MM Party Master", "mobile_number", "like", like],
			["MM Party Company", "company_name", "like", like],
		]
	rows = frappe.get_list(
		"MM Party Master",
		fields=["name", "party_name", "mobile_number", "modified"],
		or_filters=or_filters,
		order_by="modified desc",
		limit_page_length=frappe.utils.cint(limit) or 200,
		# The company match is a join on the child table: a party with two matching
		# companies would otherwise come back twice.
		distinct=True,
	)
	names = [r.name for r in rows]
	companies = {}
	if names:
		for c in frappe.get_all(
			"MM Party Company",
			filters={"parent": ["in", names], "parenttype": "MM Party Master"},
			fields=["parent", "company_name"],
			order_by="parent asc, idx asc",
		):
			if c.company_name:
				companies.setdefault(c.parent, []).append(c.company_name)
	for r in rows:
		r["companies"] = ", ".join(companies.get(r.name, []))
	return rows


@frappe.whitelist()
def all_companies(txt: str = "", limit: int = 0):
	"""Every company with the party it belongs to.

	Screens that must be filled in company-wise (inward, job work) need to find a company
	by its own name OR by the party it sits under — operators know some sites by the party
	and some by the company.

	Every company by default: a cap of 500 cut off the firms past it alphabetically, and
	their parties then showed up under the party's own name, unfindable by the firm's.
	"""
	rows = frappe.get_all(
		"MM Party Company",
		filters={"parenttype": "MM Party Master"},
		fields=["company_name", "parent as party"],
		order_by="company_name asc",
		limit_page_length=frappe.utils.cint(limit),
	)
	names = {r.party for r in rows if r.party}
	party_names = {
		p.name: (p.party_name or p.name)
		for p in frappe.get_all("MM Party Master", filters={"name": ["in", list(names)]} if names else {},
			fields=["name", "party_name"])
	}
	out = [
		{"company_name": r.company_name, "party": r.party, "party_name": party_names.get(r.party, r.party)}
		for r in rows
		if r.company_name
	]

	# A customer with no company row would simply be missing from every company picker —
	# and since Inward's Company is mandatory, that customer could not be used at all.
	# Fall back to the customer themselves so the list always covers every customer.
	covered = {o["party"] for o in out}
	for p in frappe.get_all("MM Party Master", fields=["name", "party_name"]):
		if p.name in covered:
			continue
		out.append({
			"company_name": p.party_name or p.name,
			"party": p.name,
			"party_name": p.party_name or p.name,
			# Not a company: the party standing in for one. A picker shows it by name but
			# must not save that name as the document's company.
			"is_party": 1,
		})
	out.sort(key=lambda o: (o["company_name"] or "").lower())
	txt = (txt or "").strip().lower()
	if txt:
		out = [o for o in out if txt in o["company_name"].lower() or txt in (o["party_name"] or "").lower()]
	return out


# =========================================================================== customer app login
#
# Hetvi, 2026-12-06: "the app should also have feature of customer login where they can
# place order". The customer app (/c: orders, deliveries, bobbins, New order) has been in
# the PWA since October, but a customer could only get in once someone made a User in the
# desk and linked it on the party. This is that step, done from the Party screen: the
# customer signs in with their MOBILE NUMBER (or an email, where they have one) and a
# password the admin sets.
#
# A Frappe user is keyed by an email. A customer with no email gets
# "<mobile>@customer.invalid": `.invalid` is reserved (RFC 2606) and can never deliver,
# so no mail meant for one customer can land in a stranger's inbox. They never type it;
# System Settings.allow_login_using_mobile_number lets them sign in with the number.

PLACEHOLDER_DOMAIN = "customer.invalid"


def _mobile(value):
	"""Ten digits, or None. +91 98250-12345, 098250 12345 and 9825012345 are one phone."""
	digits = re.sub(r"\D", "", value or "")
	if not digits:
		return None
	if len(digits) > 10 and digits.startswith(("91", "0")):
		digits = digits[-10:]
	if len(digits) != 10:
		frappe.throw(frappe._("Mobile number must be 10 digits."))
	return digits


def _login_info(user):
	u = frappe.db.get_value(
		"User", user, ["name", "mobile_no", "enabled", "last_login", "last_active"], as_dict=True
	)
	if not u:
		return None
	real_email = not u.name.endswith("@" + PLACEHOLDER_DOMAIN)
	return {
		"user": u.name,
		"email": u.name if real_email else None,
		"mobile": u.mobile_no or None,
		"login_id": u.mobile_no or u.name,
		"enabled": bool(u.enabled),
		"last_login": u.last_login,
		"last_active": u.last_active,
	}


@frappe.whitelist()
def customer_login(party):
	"""The party's app login as the Party screen shows it, plus what a new one would use."""
	from mahaveermetalic.mahaveer_metallic.app_access import require_staff

	require_staff()
	p = frappe.db.get_value("MM Party Master", party, ["user", "mobile_number", "email"], as_dict=True)
	if not p:
		frappe.throw(frappe._("Party {0} not found.").format(party), frappe.DoesNotExistError)
	info = _login_info(p.user) if p.user else None
	try:
		suggested_mobile = _mobile(p.mobile_number)
	except frappe.ValidationError:
		frappe.clear_last_message()
		suggested_mobile = None
	orders = frappe.db.count("MM Sales Order", {"party": party, "placed_via": "Customer App"})
	return {
		"login": info,
		"suggested_mobile": suggested_mobile,
		"suggested_email": (p.email or "").strip() or None,
		"app_orders": orders,
		"mobile_login": bool(frappe.db.get_single_value("System Settings", "allow_login_using_mobile_number")),
	}


def _owner_of(user):
	"""Who a user already belongs to, in words, or None."""
	from mahaveermetalic.mahaveer_metallic.app_access import STAFF_ROLES

	party = frappe.db.get_value("MM Party Master", {"user": user}, ["name", "party_name"], as_dict=True)
	if party:
		return frappe._("customer {0}").format(party.party_name or party.name)
	vendor = frappe.db.get_value("MM Vendor Master", {"user": user}, "name")
	if vendor:
		return frappe._("supplier {0}").format(vendor)
	if user in ("Administrator", "Guest") or set(frappe.get_roles(user)) & STAFF_ROLES:
		return frappe._("a staff login")
	return None


@frappe.whitelist(methods=["POST"])
def save_customer_login(party, mobile=None, email=None, password=None):
	"""Give the party an app login, or change the mobile / password of the one it has.

	Admin only: it hands someone outside the company a way in.
	"""
	from mahaveermetalic.mahaveer_metallic.app_access import CUSTOMER_ROLE, require_admin

	require_admin(frappe._("give a customer an app login"))
	p = frappe.db.get_value("MM Party Master", party, ["name", "party_name", "user"], as_dict=True)
	if not p:
		frappe.throw(frappe._("Party {0} not found.").format(party), frappe.DoesNotExistError)
	mobile = _mobile(mobile)
	email = (email or "").strip().lower() or None
	if email:
		frappe.utils.validate_email_address(email, throw=True)
		if email.endswith("@" + PLACEHOLDER_DOMAIN):
			email = None
	password = password or None

	if mobile:
		holder = frappe.db.get_value("User", {"mobile_no": mobile}, "name")
		if holder and holder != p.user:
			whose = _owner_of(holder) or holder
			frappe.throw(
				frappe._("{0} already signs in {1}. Use another mobile number for this customer, or an email.").format(
					mobile, whose
				)
			)

	if p.user and frappe.db.exists("User", p.user):
		user = frappe.get_doc("User", p.user)
		if not mobile and not user.mobile_no and user.name.endswith("@" + PLACEHOLDER_DOMAIN):
			frappe.throw(frappe._("Enter the mobile number this customer signs in with."))
		if password:
			_check_password(password, user)
		changed = []
		dirty = False
		if mobile and user.mobile_no != mobile:
			user.mobile_no = mobile
			changed.append(frappe._("mobile {0}").format(mobile))
			dirty = True
		if CUSTOMER_ROLE not in [r.role for r in user.roles]:
			user.append("roles", {"role": CUSTOMER_ROLE})
			dirty = True
		if dirty:
			user.flags.ignore_permissions = True
			user.save()
		if password:
			# Straight to the password table: User.save would also mail a "your password was
			# changed" alert, which for a mobile-only login goes to an address that cannot
			# receive it. Every open session of the login is ended: a reset is often because
			# a phone changed hands.
			from frappe.utils.password import update_password

			update_password(user.name, password, logout_all_sessions=True)
			changed.append(frappe._("password"))
		if changed:
			_note(party, frappe._("App login changed: {0}.").format(", ".join(changed)))
		return customer_login(party)

	# A new login.
	if not mobile and not email:
		frappe.throw(frappe._("Enter the customer's mobile number (or an email) to sign in with."))
	if not password:
		frappe.throw(frappe._("Set a password for the customer."))
	name = email or f"{mobile}@{PLACEHOLDER_DOMAIN}"
	if frappe.db.exists("User", name):
		whose = _owner_of(name)
		if whose:
			frappe.throw(frappe._("{0} is already the login of {1}.").format(email or mobile, whose))
		user = frappe.get_doc("User", name)
	else:
		user = frappe.new_doc("User")
		user.email = name
		user.send_welcome_email = 0
	user.first_name = (p.party_name or p.name)[:140]
	user.enabled = 1
	if mobile:
		user.mobile_no = mobile
	_check_password(password, user)
	user.new_password = password
	if CUSTOMER_ROLE not in [r.role for r in user.roles]:
		user.append("roles", {"role": CUSTOMER_ROLE})
	user.flags.ignore_permissions = True
	user.flags.no_welcome_mail = True
	user.save() if not user.is_new() else user.insert()
	# Set directly, not through a save of the party: the Party screen may be open with the
	# old values, and the next "Save changes" there must not collide with this one.
	frappe.db.set_value("MM Party Master", party, "user", user.name, update_modified=False)
	_note(party, frappe._("App login given: signs in with {0}.").format(mobile or email))
	return customer_login(party)


@frappe.whitelist(methods=["POST"])
def set_customer_login_enabled(party, enabled):
	"""Turn the customer's way in off (or back on). Off also ends their open sessions."""
	from mahaveermetalic.mahaveer_metallic.app_access import require_admin

	require_admin(frappe._("turn a customer's app login on or off"))
	user = frappe.db.get_value("MM Party Master", party, "user")
	if not user or not frappe.db.exists("User", user):
		frappe.throw(frappe._("This customer has no app login."))
	enabled = frappe.utils.cint(enabled)
	doc = frappe.get_doc("User", user)
	if doc.enabled != enabled:
		doc.enabled = enabled
		doc.flags.ignore_permissions = True
		doc.save()
		if not enabled:
			from frappe.sessions import clear_sessions

			clear_sessions(user=user, force=True)
		_note(party, frappe._("App login turned on.") if enabled else frappe._("App login turned off."))
	return customer_login(party)


def _check_password(password, user):
	"""The site's password policy, with the reason in words when it refuses."""
	from frappe.core.doctype.user.user import test_password_strength

	if len(password) < 8:
		frappe.throw(frappe._("Password must be at least 8 characters."))
	result = test_password_strength(
		password, user_data=(user.first_name, user.middle_name, user.last_name, user.email, user.birth_date)
	)
	feedback = (result or {}).get("feedback")
	if feedback and not feedback.get("password_policy_validation_passed", False):
		# Frappe's own refusal is an HTML alert; the Party screen shows plain words.
		why = " ".join(x for x in [feedback.get("warning") or "", *(feedback.get("suggestions") or [])] if x)
		frappe.throw(frappe._("This password is too easy to guess. {0}").format(why).strip())


def _note(party, text):
	frappe.get_doc({
		"doctype": "Comment",
		"comment_type": "Info",
		"reference_doctype": "MM Party Master",
		"reference_name": party,
		"content": text,
	}).insert(ignore_permissions=True)
