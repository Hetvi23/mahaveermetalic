# Copyright (c) 2026, Mahaveer and contributors
# License: MIT
"""Customers sign in to the app with their mobile number (Hetvi, 2026-12-06).

The Party screen now gives a customer an app login keyed by their mobile; Frappe only
looks a login up by mobile when System Settings allows it. Staff are unaffected: an
email still signs in exactly as before.
"""

import frappe


def execute():
	frappe.db.set_single_value("System Settings", "allow_login_using_mobile_number", 1)
