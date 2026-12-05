# Copyright (c) 2026, Mahaveer and contributors
# License: MIT
"""Retire MM Operations, MM Inventory Manager and MM Sales Team.

The staff roles are now three (staff_roles_before_sync). Anybody holding only a retired
role becomes MM Production — Hetvi put manager@ / manager2@ (MM Operations) there — and
the retired roles are taken off every user and switched off. They are disabled rather than
deleted, so nothing that ever named them breaks.
"""

import frappe

RETIRED = ("MM Operations", "MM Inventory Manager", "MM Sales Team")
STAFF_ROLES = {"MM Admin", "MM Accountant", "MM Production"}


def execute():
	users = frappe.get_all(
		"Has Role", filters={"role": ["in", RETIRED], "parenttype": "User"}, pluck="parent", distinct=True
	)
	for name in users:
		if name in ("Administrator", "Guest"):
			continue
		user = frappe.get_doc("User", name)
		if not STAFF_ROLES & {r.role for r in user.roles}:
			user.append("roles", {"role": "MM Production"})
		user.roles = [r for r in user.roles if r.role not in RETIRED]
		user.flags.ignore_permissions = True
		user.save()

	# The Employee Master's Role is a Select, so renaming the Role doc did not reach it.
	frappe.db.sql("update `tabMM Employee Master` set role = 'MM Accountant' where role = 'MM Accounts'")
	frappe.db.sql(
		"update `tabMM Employee Master` set role = 'MM Production' where role in %(r)s", {"r": RETIRED}
	)

	for role in RETIRED:
		if frappe.db.exists("Role", role):
			frappe.db.set_value("Role", role, "disabled", 1)
	frappe.db.delete("Custom DocPerm", {"role": ["in", RETIRED]})
	frappe.clear_cache()
