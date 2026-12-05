# Copyright (c) 2026, Mahaveer and contributors
# License: MIT

import frappe

# desk_access 0 for MM Supplier: suppliers use the SPA only, not the Frappe desk.
MM_ROLES = [
	# THE THREE STAFF ROLES (Hetvi, 2026-12-05). All three see everything and add new
	# entries; only MM Admin changes or removes anything once it is saved.
	{"role_name": "MM Admin", "desk_access": 1},
	# Also signs the job-work hisab first, and enters the bill number once the admin has
	# agreed it — the two halves of that flow are two people.
	{"role_name": "MM Accountant", "desk_access": 1},
	{"role_name": "MM Production", "desk_access": 1},
	{"role_name": "MM Supplier", "desk_access": 0},
	# A customer's own login: their orders, deliveries and bobbins in the app, nothing else.
	{"role_name": "MM Customer", "desk_access": 0},
]


def create_roles():
	for row in MM_ROLES:
		if frappe.db.exists("Role", row["role_name"]):
			continue
		doc = frappe.new_doc("Role")
		doc.update(row)
		doc.insert(ignore_permissions=True)


def after_install():
	create_roles()
