# Copyright (c) 2026, Mahaveer and contributors
# License: MIT

from frappe.model.document import Document


class MMChatMessage(Document):
	"""One line in the office chat on the Admin Dashboard. Sender = owner, time = creation."""
