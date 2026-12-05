# Copyright (c) 2026, Mahaveer and contributors
# License: MIT
"""Three staff roles — MM Admin, MM Accountant, MM Production — before the doctypes sync.

Hetvi, 2026-12-05: "make these roles … Admin, Accountant, Production". The doctype
permissions name MM Accountant, so it has to exist before they are synced: MM Accounts is
renamed to it (users and the job hisab steps carry over with the rename), and any of the
three that is missing is created. Moving users off the retired roles happens after the
sync, in staff_roles_after_sync.
"""

import frappe

STAFF_ROLES = ("MM Admin", "MM Accountant", "MM Production")


def execute():
	if frappe.db.exists("Role", "MM Accounts") and not frappe.db.exists("Role", "MM Accountant"):
		frappe.rename_doc("Role", "MM Accounts", "MM Accountant", force=True, show_alert=False)
		frappe.db.set_value("Role", "MM Accountant", "role_name", "MM Accountant")
	for role in STAFF_ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)
		frappe.db.set_value("Role", role, "disabled", 0)
