export type FieldType =
	| "Data"
	| "Small Text"
	| "Select"
	| "Link"
	| "Check"
	| "Currency"
	| "Float"
	| "Int"
	| "Date"
	| "Datetime"
	| "Percent";

export type FieldSchema = {
	fieldname: string;
	label: string;
	fieldtype: FieldType;
	options?: string;
	reqd?: boolean;
	readOnly?: boolean;
	default?: string;
	/** Conditional visibility: only show this field/column when the sibling
	 * `field`'s current value is one of `in`. Evaluated against the record
	 * (top-level fields) or the row (child-table columns). */
	dependsOn?: { field: string; in: string[] };
	/** For a Link field: filter the linked options so the target doc's `field`
	 * equals the current record's `fromField` value (skipped when that value is
	 * empty, so it shows everything until the source is chosen). e.g. Branch
	 * filtered by the record's selected Location. */
	linkFilters?: { field: string; fromField: string }[];
};

export type ChildTableSchema = {
	fieldname: string;
	label: string;
	childDoctype: string;
	columns: FieldSchema[];
	/** Require ≥1 non-empty row after cleanup */
	reqd?: boolean;
};

export type NavGroup = "masters" | "operations" | "tools";

/** Grouped fields on the record form (visual sections, same payload). */
export type FormSectionConfig = {
	id: string;
	title: string;
	description?: string;
	fieldnames: string[];
	/** Optional "same as above" checkbox that copies values from source fields
	 * into target fields (and locks the targets while ticked). */
	sameAs?: {
		label: string;
		/** Each pair copies the `from` field's current value into the `to` field. */
		map: { from: string; to: string }[];
	};
};

export type DocRegistryEntry = {
	slug: string;
	routeBase: string;
	doctype: string;
	title: string;
	/** Shown under the title on list screens */
	listTagline?: string;
	listColumns: { fieldname: string; label: string }[];
	searchField?: string;
	/** A whitelisted method that returns the list rows itself, given `q` — for a list whose
	 *  search has to reach past the doctype's own fields (a child table, say). Rows carry
	 *  `name` and every listColumns fieldname. */
	listMethod?: string;
	/** Search box text, when "Search <searchField>…" would undersell what it matches. */
	searchPlaceholder?: string;
	fields: FieldSchema[];
	childTables?: ChildTableSchema[];
	/** Draft → submitted */
	isSubmittable?: boolean;
	/** Sidebar grouping */
	navGroup?: NavGroup;
	/** When omitted, a single “Details” section is used */
	formSections?: FormSectionConfig[];
};

/** Evaluate a field's `dependsOn` against a record/row. No rule → always visible. */
export function isFieldVisible(field: FieldSchema, record: Record<string, unknown>): boolean {
	const dep = field.dependsOn;
	if (!dep) return true;
	return dep.in.includes(String(record[dep.field] ?? ""));
}

export function resolveFormSections(meta: DocRegistryEntry): FormSectionConfig[] {
	if (meta.formSections?.length) return meta.formSections;
	return [{ id: "main", title: "Details", fieldnames: meta.fields.map((f) => f.fieldname) }];
}

/** All modules shown in the SPA nav + routes */
export const DOC_REGISTRY: DocRegistryEntry[] = [
	{
		slug: "party",
		routeBase: "/masters/party",
		doctype: "MM Party Master",
		title: "Party Master",
		listTagline: "Customers, billing identities, and how you reach them.",
		navGroup: "masters",
		formSections: [
			{
				id: "identity",
				title: "Identity & reach",
				description: "Legal / trading name and primary contact channels.",
				fieldnames: ["party_name", "mobile_number", "email", "address"],
			},
			{
				id: "poc",
				title: "Point of contact",
				description: "Optional on-site or alternate contact.",
				fieldnames: ["poc_name", "poc_number"],
				sameAs: {
					label: "Same as above (use Name & Mobile Number)",
					map: [
						{ from: "party_name", to: "poc_name" },
						{ from: "mobile_number", to: "poc_number" },
					],
				},
			},
			{
				id: "refs",
				title: "References",
				description: "Map to legacy or external numbering.",
				fieldnames: ["reference", "reference_number"],
			},
			{
				id: "app",
				title: "Customer app",
				description:
					"When this customer's open orders fall below the minimum, they and the admins get a reminder. " +
					"Their app login is set up below, once the customer is saved.",
				fieldnames: ["min_order_threshold_kg"],
			},
		],
		listColumns: [
			{ fieldname: "party_name", label: "Name" },
			// The firms the customer trades as — shown so a search by company says which matched.
			{ fieldname: "companies", label: "Companies" },
			{ fieldname: "mobile_number", label: "Mobile" },
			{ fieldname: "modified", label: "Updated" },
		],
		searchField: "party_name",
		// Searches the companies under each party too (Hetvi: "search by company as well").
		listMethod: "mahaveermetalic.mahaveer_metallic.api.party.party_master_list",
		searchPlaceholder: "Search name, company or mobile…",
		fields: [
			{ fieldname: "party_name", label: "Name", fieldtype: "Data", reqd: true },
			{ fieldname: "mobile_number", label: "Mobile Number", fieldtype: "Data", reqd: true },
			{ fieldname: "email", label: "Email", fieldtype: "Data" },
			{ fieldname: "address", label: "Address", fieldtype: "Small Text" },
			{ fieldname: "poc_name", label: "POC Name", fieldtype: "Data" },
			{ fieldname: "poc_number", label: "POC Number", fieldtype: "Data" },
			{ fieldname: "reference", label: "Reference", fieldtype: "Data" },
			{ fieldname: "reference_number", label: "Reference Number", fieldtype: "Data" },
			// No "user" field: the login is the CustomerLoginPanel's, through its own endpoint, so a
			// "Save changes" made with the form open can never unlink a login given meanwhile.
			{ fieldname: "min_order_threshold_kg", label: "Minimum Order Threshold (Kg)", fieldtype: "Float" },
		],
		childTables: [
			{
				fieldname: "companies",
				label: "Company (multiple)",
				childDoctype: "MM Party Company",
				reqd: true,
				columns: [{ fieldname: "company_name", label: "Company", fieldtype: "Data", reqd: true }],
			},
		],
	},
	{
		slug: "item",
		routeBase: "/masters/item",
		doctype: "MM Item Master",
		title: "Item Master",
		listTagline: "Material types used across SO, inward, and inventory.",
		navGroup: "masters",
		formSections: [
			{
				id: "def",
				title: "Item definition",
				description: "Classification drives reporting and stock views.",
				fieldnames: ["item_type", "item_name"],
			},
		],
		listColumns: [
			{ fieldname: "item_name", label: "Name" },
			{ fieldname: "item_type", label: "Type" },
		],
		searchField: "item_name",
		fields: [
			{
				fieldname: "item_type",
				label: "Type",
				fieldtype: "Select",
				reqd: true,
				options: "Cut\nPatti\nJari\nKasab\nRoll",
				// Nearly everything catalogued here is a roll — it is what arrives on a
				// challan and what stock is held as. Typing the same answer every time is
				// what a default is for; the other four stay one click away.
				default: "Roll",
			},
			{ fieldname: "item_name", label: "Name", fieldtype: "Data", reqd: true },
		],
	},
	{
		slug: "cut-patty",
		routeBase: "/masters/cut-patty",
		doctype: "MM Cut Patty Config",
		title: "Cut · Patty Config",
		listTagline: "How many patty a cut normally yields — the figure cutting starts from.",
		navGroup: "masters",
		formSections: [
			{
				id: "cp1",
				title: "Cut",
				description:
					"Set a count, a per-patty weight, or both. Cutting fetches this as the starting " +
					"figure and the operator can still change it on the day.",
				fieldnames: ["cut", "no_of_patty", "weight_per_patty"],
			},
			{ id: "cp2", title: "Notes", fieldnames: ["notes"] },
		],
		listColumns: [
			{ fieldname: "cut", label: "Cut" },
			{ fieldname: "no_of_patty", label: "No of Patty" },
			{ fieldname: "weight_per_patty", label: "Kg / Patty" },
		],
		searchField: "cut",
		fields: [
			{ fieldname: "cut", label: "Cut", fieldtype: "Data", reqd: true },
			{ fieldname: "no_of_patty", label: "No of Patty", fieldtype: "Int" },
			{ fieldname: "weight_per_patty", label: "Weight per Patty (Kg)", fieldtype: "Float" },
			{ fieldname: "notes", label: "Notes", fieldtype: "Small Text" },
		],
	},
	{
		slug: "vendor",
		routeBase: "/masters/vendor",
		doctype: "MM Vendor Master",
		title: "Vendor Master",
		listTagline: "Purchase-side counterparties.",
		navGroup: "masters",
		formSections: [
			{
				id: "v1",
				title: "Vendor profile",
				fieldnames: ["vendor_name", "mobile_no", "email"],
			},
			{ id: "v2", title: "Address", fieldnames: ["address"] },
			{
				id: "v3",
				title: "Supplier login",
				description: "Link a User to let this supplier log in and see only their own POs / pending.",
				fieldnames: ["user"],
			},
		],
		listColumns: [
			{ fieldname: "vendor_name", label: "Name" },
			{ fieldname: "mobile_no", label: "Mobile" },
		],
		searchField: "vendor_name",
		fields: [
			{ fieldname: "vendor_name", label: "Name", fieldtype: "Data", reqd: true },
			{ fieldname: "mobile_no", label: "Mobile No", fieldtype: "Data", reqd: true },
			{ fieldname: "email", label: "Email", fieldtype: "Data" },
			{ fieldname: "address", label: "Address", fieldtype: "Small Text" },
			{ fieldname: "user", label: "Login User", fieldtype: "Link", options: "User" },
			// What this person may do. Saving the record grants it to their Login User —
			// there was no way to give anyone a permission without opening the Frappe desk,
			// which is the one place these operators are not meant to go.
			{
				fieldname: "role", label: "Role", fieldtype: "Select",
				options: "\nMM Admin\nMM Accountant\nMM Production\nMM Supplier",
			},
		],
	},
	{
		slug: "bobbin",
		routeBase: "/masters/bobbin",
		doctype: "MM Bobbin Master",
		title: "Bobbin Master",
		listTagline: "Bobbin types used on challans and tracking.",
		navGroup: "masters",
		formSections: [{ id: "b1", title: "Bobbin specification", fieldnames: ["bobbin_name", "quality", "weight", "owner_type", "party"] }],
		listColumns: [
			{ fieldname: "bobbin_name", label: "Name" },
			{ fieldname: "quality", label: "Quality" },
			{ fieldname: "weight", label: "Weight (Kg)" },
			{ fieldname: "owner_type", label: "Whose" },
		],
		searchField: "bobbin_name",
		fields: [
			{ fieldname: "bobbin_name", label: "Name", fieldtype: "Data", reqd: true },
			{ fieldname: "quality", label: "Quality", fieldtype: "Data" },
			{ fieldname: "weight", label: "Weight (Kg)", fieldtype: "Float" },
			{ fieldname: "owner_type", label: "Whose Bobbin", fieldtype: "Select", options: "MM\nParty", default: "MM" },
			{ fieldname: "party", label: "Party", fieldtype: "Link", options: "MM Party Master", dependsOn: { field: "owner_type", in: ["Party"] } },
		],
	},
	{
		slug: "employee",
		routeBase: "/masters/employee",
		doctype: "MM Employee Master",
		title: "Employee Master",
		listTagline: "People mapped to locations and departments.",
		navGroup: "masters",
		formSections: [
			{ id: "e1", title: "Person", fieldnames: ["employee_name", "mobile_number", "user", "role"] },
			{ id: "e2", title: "Placement", description: "Drives branch/location on inwards this user posts.", fieldnames: ["branch", "location", "department"] },
		],
		listColumns: [
			{ fieldname: "employee_name", label: "Name" },
			{ fieldname: "branch", label: "Branch" },
			{ fieldname: "location", label: "Location" },
			{ fieldname: "department", label: "Department" },
		],
		searchField: "employee_name",
		fields: [
			{ fieldname: "employee_name", label: "Name", fieldtype: "Data", reqd: true },
			{ fieldname: "mobile_number", label: "Mobile Number", fieldtype: "Data" },
			{ fieldname: "user", label: "Login User", fieldtype: "Link", options: "User" },
			{ fieldname: "branch", label: "Branch", fieldtype: "Link", options: "MM Branch", linkFilters: [{ field: "location", fromField: "location" }] },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master" },
			{ fieldname: "department", label: "Department", fieldtype: "Data" },
		],
	},
	{
		slug: "location",
		routeBase: "/masters/location",
		doctype: "MM Location Master",
		title: "Location Master",
		listTagline: "Sites used for stock and inward.",
		navGroup: "masters",
		formSections: [
			{ id: "l1", title: "Site", fieldnames: ["location_name", "contact_number"] },
			{ id: "l2", title: "Address", fieldnames: ["address"] },
		],
		listColumns: [
			{ fieldname: "location_name", label: "Name" },
			{ fieldname: "contact_number", label: "Contact" },
		],
		searchField: "location_name",
		fields: [
			{ fieldname: "location_name", label: "Name", fieldtype: "Data", reqd: true },
			{ fieldname: "address", label: "Address", fieldtype: "Small Text", reqd: true },
			{ fieldname: "contact_number", label: "Contact Number", fieldtype: "Data" },
		],
	},
	{
		slug: "lot",
		routeBase: "/masters/lot",
		doctype: "MM Lot",
		title: "Lots",
		listTagline: "Lot ids per colour (LT1/26-27), linked to their Veermetlon challan.",
		navGroup: "masters",
		formSections: [{ id: "l1", title: "Lot", fieldnames: ["lot_id", "color", "challan_number", "financial_year"] }],
		listColumns: [
			{ fieldname: "lot_id", label: "Lot ID" },
			{ fieldname: "color", label: "Color" },
			{ fieldname: "challan_number", label: "Challan No" },
			{ fieldname: "financial_year", label: "FY" },
		],
		searchField: "lot_id",
		fields: [
			{ fieldname: "lot_id", label: "Lot ID", fieldtype: "Data", readOnly: true },
			{ fieldname: "color", label: "Color", fieldtype: "Link", options: "MM Item Master", reqd: true },
			{ fieldname: "challan_number", label: "Challan No", fieldtype: "Data" },
			{ fieldname: "financial_year", label: "Financial Year", fieldtype: "Data", readOnly: true },
		],
	},
	{
		// The nav has always linked to /masters/item-type, but there was no entry here, so
		// the page resolved to nothing — "Item Type not working".
		slug: "item-type",
		routeBase: "/masters/item-type",
		doctype: "MM Item Type Master",
		title: "Item Type",
		listTagline: "Item types used to classify colours and rolls.",
		navGroup: "masters",
		formSections: [{ id: "it1", title: "Item Type", fieldnames: ["type_name"] }],
		listColumns: [{ fieldname: "type_name", label: "Item Type" }],
		searchField: "type_name",
		fields: [
			{ fieldname: "type_name", label: "Item Type", fieldtype: "Data", reqd: true },
		],
	},
	{
		slug: "branch",
		routeBase: "/masters/branch",
		doctype: "MM Branch",
		title: "Branch",
		listTagline: "Branches used across orders, inward and stock.",
		navGroup: "masters",
		formSections: [{ id: "b1", title: "Branch", fieldnames: ["branch_name", "location"] }],
		listColumns: [
			{ fieldname: "branch_name", label: "Branch" },
			{ fieldname: "location", label: "Location" },
		],
		searchField: "branch_name",
		fields: [
			{ fieldname: "branch_name", label: "Branch Name", fieldtype: "Data", reqd: true },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master", reqd: true },
		],
	},
	{
		slug: "roll",
		routeBase: "/roll-inventory",
		doctype: "MM Roll Inventory",
		title: "Roll inventory",
		listTagline: "Balances by location, color, size, and lot.",
		navGroup: "operations",
		formSections: [
			{
				id: "r1",
				title: "Identification",
				description: "Roll / lot identity and where stock sits.",
				fieldnames: ["roll_no", "lot_number", "branch", "location", "supplier", "item_type"],
			},
			{
				id: "r2",
				title: "Variant",
				description: "What the roll represents on the floor.",
				fieldnames: ["color_name"],
			},
			{ id: "r3", title: "Stock states", fieldnames: ["stock_weight", "stock_box", "reserved_weight", "issued_weight", "available_weight", "reorder_weight"] },
		],
		listColumns: [
			{ fieldname: "location", label: "Location" },
			{ fieldname: "color_name", label: "Color" },
			{ fieldname: "stock_weight", label: "Wt" },
		],
		searchField: "color_name",
		fields: [
			{ fieldname: "roll_no", label: "Roll No", fieldtype: "Data" },
			{ fieldname: "lot_number", label: "Lot Number", fieldtype: "Data" },
			{ fieldname: "branch", label: "Branch", fieldtype: "Link", options: "MM Branch", linkFilters: [{ field: "location", fromField: "location" }] },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master", reqd: true },
			{ fieldname: "supplier", label: "Supplier", fieldtype: "Link", options: "MM Vendor Master" },
			{ fieldname: "color_name", label: "Color", fieldtype: "Data", reqd: true },
			{ fieldname: "item_type", label: "Item Type", fieldtype: "Link", options: "MM Item Master" },
			{ fieldname: "stock_weight", label: "Stock (Weight)", fieldtype: "Float" },
			{ fieldname: "stock_box", label: "Stock (Box)", fieldtype: "Float" },
			{ fieldname: "reserved_weight", label: "Reserved (Weight)", fieldtype: "Float" },
			{ fieldname: "issued_weight", label: "Issued (Weight)", fieldtype: "Float" },
			{ fieldname: "available_weight", label: "Available (Weight)", fieldtype: "Float", readOnly: true },
			{ fieldname: "reorder_weight", label: "Reorder Level (Weight)", fieldtype: "Float" },
		],
	},
	{
		slug: "sales-order",
		routeBase: "/sales-order",
		doctype: "MM Sales Order",
		title: "Sales Orders",
		listTagline: "Commercial header, planning, and line-wise pricing.",
		navGroup: "operations",
		formSections: [
			{
				id: "so-h",
				title: "Order header",
				description: "Branch & location (auto-filled from your profile), dates, and sold-to party.",
				fieldnames: ["branch", "location", "transaction_date", "delivery_date", "party"],
			},
			{
				id: "so-x",
				title: "Production & control",
				description: "Weights, production % and lock are system-driven.",
				fieldnames: [
					"ordered_weight",
					"inwarded_weight",
					"required_weight",
					"production_completed_percent",
					"order_locked",
				],
			},
		],
		listColumns: [
			{ fieldname: "name", label: "SO No" },
			{ fieldname: "transaction_date", label: "Date" },
			{ fieldname: "delivery_date", label: "Delivery" },
			{ fieldname: "party", label: "Party" },
			{ fieldname: "ordered_weight", label: "Weight" },
			{ fieldname: "inwarded_weight", label: "Inwards" },
			{ fieldname: "required_weight", label: "Required" },
			{ fieldname: "order_locked", label: "Locked" },
		],
		searchField: "party",
		fields: [
			{
				fieldname: "naming_series",
				label: "Series",
				fieldtype: "Select",
				reqd: true,
				options: "MM-SO-.YYYY.-",
				default: "MM-SO-.YYYY.-",
			},
			{ fieldname: "transaction_date", label: "Date", fieldtype: "Date", reqd: true },
			{ fieldname: "delivery_date", label: "Delivery Date", fieldtype: "Date" },
			{ fieldname: "branch", label: "Branch", fieldtype: "Link", options: "MM Branch", linkFilters: [{ field: "location", fromField: "location" }] },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master" },
			{ fieldname: "party", label: "Party", fieldtype: "Link", options: "MM Party Master", reqd: true },
			{ fieldname: "ordered_weight", label: "Order Weight (Kg)", fieldtype: "Float", readOnly: true },
			{ fieldname: "inwarded_weight", label: "Inwards (Kg)", fieldtype: "Float", readOnly: true },
			{ fieldname: "required_weight", label: "Required (Kg)", fieldtype: "Float", readOnly: true },
			{
				fieldname: "production_completed_percent",
				label: "Production %",
				fieldtype: "Percent",
				readOnly: true,
			},
			{ fieldname: "order_locked", label: "Locked", fieldtype: "Check", readOnly: true },
		],
		childTables: [
			{
				fieldname: "items",
				label: "Line items",
				childDoctype: "MM Sales Order Item",
				reqd: true,
				columns: [
					{ fieldname: "color_name", label: "Color", fieldtype: "Data", reqd: true },
					{ fieldname: "delivery_date", label: "Delivery date", fieldtype: "Date" },
					{ fieldname: "qty_weight", label: "Qty (weight)", fieldtype: "Float", readOnly: true },
					{ fieldname: "qty_box", label: "Qty (box)", fieldtype: "Float" },
					// Weight follows the box on a box line, which is why the weight above is
					// read-only — see MMSalesOrder._derive_box_weights.
					{ fieldname: "weight_per_box", label: "Wt / box", fieldtype: "Float" },
					{ fieldname: "cut", label: "Size", fieldtype: "Data" },
					{ fieldname: "sale_rate", label: "Sale rate", fieldtype: "Currency", reqd: true },
					{ fieldname: "purchase_party", label: "Supplier", fieldtype: "Link", options: "MM Vendor Master" },
					{ fieldname: "purchase_rate", label: "Purchase rate", fieldtype: "Currency" },
				],
			},
		],
	},
	{
		slug: "purchase-order",
		routeBase: "/purchase-order",
		doctype: "MM Purchase Order",
		title: "Purchase Orders",
		listTagline: "Buy-side cover when roll stock is short.",
		navGroup: "operations",
		formSections: [
			{
				id: "po1",
				title: "Linkage",
				description: "Branch & location (auto-filled), supplier, and SO linkage. Auto-generated per order line; editable.",
				fieldnames: ["branch", "location", "transaction_date", "supplier", "sales_order", "po_number"],
			},
			{ id: "po2", title: "Material", fieldnames: ["color", "cut", "qty_kg", "qty_box", "rate"] },
			{ id: "po3", title: "Logistics", fieldnames: ["delivery_date"] },
		],
		listColumns: [
			{ fieldname: "name", label: "PO No" },
			{ fieldname: "sales_order", label: "SO" },
			{ fieldname: "supplier", label: "Supplier" },
			{ fieldname: "color", label: "Color" },
			{ fieldname: "qty_kg", label: "Qty KG" },
			{ fieldname: "status", label: "Status" },
		],
		searchField: "color",
		fields: [
			{ fieldname: "transaction_date", label: "Date", fieldtype: "Date", reqd: true },
			{ fieldname: "branch", label: "Branch", fieldtype: "Link", options: "MM Branch", linkFilters: [{ field: "location", fromField: "location" }] },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master" },
			{ fieldname: "supplier", label: "Supplier", fieldtype: "Link", options: "MM Vendor Master" },
			{ fieldname: "sales_order", label: "SO reference", fieldtype: "Link", options: "MM Sales Order" },
			{ fieldname: "po_number", label: "PO number (= SO)", fieldtype: "Data", readOnly: true },
			{ fieldname: "status", label: "Status", fieldtype: "Select", options: "Pending\nPartially Received\nReceived", readOnly: true },
			{ fieldname: "color", label: "Color", fieldtype: "Link", options: "MM Item Master", reqd: true },
			{ fieldname: "cut", label: "Size", fieldtype: "Data" },
			{ fieldname: "qty_kg", label: "Qty (KG)", fieldtype: "Float" },
			{ fieldname: "qty_box", label: "Qty (Box)", fieldtype: "Float" },
			{ fieldname: "rate", label: "Rate", fieldtype: "Currency" },
			{ fieldname: "delivery_date", label: "Delivery date", fieldtype: "Date" },
			{ fieldname: "so_item", label: "SO Item Ref", fieldtype: "Data", readOnly: true },
		],
	},
	{
		slug: "sales-challan",
		routeBase: "/sales-challan",
		doctype: "MM Sales Challan",
		title: "Sales Challan",
		listTagline: "Delivery challans for goods sent to customers.",
		navGroup: "operations",
		formSections: [
			{ id: "sc1", title: "Challan", fieldnames: ["transaction_date", "party", "sales_order", "branch", "location", "challan_no"] },
			{ id: "sc2", title: "Transport", fieldnames: ["transport", "vehicle_no"] },
			{ id: "sc3", title: "Items", fieldnames: ["items"] },
			{ id: "sc4", title: "Notes", fieldnames: ["remarks"] },
		],
		listColumns: [
			{ fieldname: "name", label: "Challan" },
			{ fieldname: "transaction_date", label: "Date" },
			{ fieldname: "party", label: "Party" },
			{ fieldname: "total_box", label: "Box" },
			{ fieldname: "total_weight", label: "Weight" },
		],
		searchField: "party",
		fields: [
			{ fieldname: "transaction_date", label: "Challan date", fieldtype: "Date", reqd: true },
			{ fieldname: "party", label: "Company / Party", fieldtype: "Link", options: "MM Party Master", reqd: true },
			{ fieldname: "sales_order", label: "Sales Order", fieldtype: "Link", options: "MM Sales Order" },
			{ fieldname: "branch", label: "Branch", fieldtype: "Link", options: "MM Branch", linkFilters: [{ field: "location", fromField: "location" }] },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master" },
			{ fieldname: "challan_no", label: "Manual challan no", fieldtype: "Data" },
			{ fieldname: "transport", label: "Transport / Courier", fieldtype: "Data" },
			{ fieldname: "vehicle_no", label: "Vehicle no", fieldtype: "Data" },
			{ fieldname: "remarks", label: "Remarks", fieldtype: "Small Text" },
			{
				fieldname: "items",
				label: "Items",
				fieldtype: "Table",
				options: "MM Sales Challan Item",
				columns: [
					{ fieldname: "color_name", label: "Color", fieldtype: "Link", options: "MM Item Master", reqd: true },
					{ fieldname: "cut", label: "Size", fieldtype: "Data" },
					{ fieldname: "qty_box", label: "Box", fieldtype: "Float" },
					{ fieldname: "weight", label: "Weight (Kg)", fieldtype: "Float" },
				],
			},
		],
	},
	{
		slug: "bobbin-tracking",
		routeBase: "/bobbin-tracking",
		doctype: "MM Bobbin Box Tracking",
		title: "Bobbin / Box tracking",
		listTagline: "Challan-based movement of bobbins and boxes.",
		navGroup: "operations",
		formSections: [
			{
				id: "bb1",
				title: "Challan",
				description: "Branch & location (auto-filled), direction of movement and counterparty.",
				fieldnames: ["branch", "location", "challan_number", "chalan_date", "given_received", "party", "job_work_flag", "against_job_out", "note"],
			},
		],
		listColumns: [
			{ fieldname: "challan_number", label: "Challan" },
			{ fieldname: "chalan_date", label: "Date" },
			{ fieldname: "given_received", label: "Given/Recv" },
			{ fieldname: "party", label: "Party" },
			{ fieldname: "job_work_flag", label: "Job work" },
		],
		searchField: "challan_number",
		fields: [
			{ fieldname: "branch", label: "Branch", fieldtype: "Link", options: "MM Branch", linkFilters: [{ field: "location", fromField: "location" }] },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master" },
			{ fieldname: "challan_number", label: "Challan number", fieldtype: "Data", reqd: true },
			{ fieldname: "chalan_date", label: "Chalan Date", fieldtype: "Date", reqd: true },
			{
				fieldname: "given_received",
				label: "Given / Received",
				fieldtype: "Select",
				reqd: true,
				options: "Given\nReceived",
				default: "Given",
			},
			{ fieldname: "party", label: "Party", fieldtype: "Link", options: "MM Party Master", reqd: true },
			{ fieldname: "job_work_flag", label: "Is Job Work", fieldtype: "Check" },
			// Only asked for once the tick is on, and scoped to the party's own Job Outs:
			// this is what lets the job hisab attribute the bobbins to a challan. Without
			// it the movement reaches the ledger attached to nothing.
			{
				fieldname: "against_job_out", label: "Against Job Out", fieldtype: "Link",
				options: "MM Sales Challan",
				dependsOn: { field: "job_work_flag", in: ["1"] },
				linkFilters: [{ field: "party", fromField: "party" }],
			},
			{ fieldname: "note", label: "Note", fieldtype: "Small Text" },
		],
		childTables: [
			{
				fieldname: "lines",
				label: "Bobbin / box lines",
				childDoctype: "MM Bobbin Box Line",
				reqd: true,
				columns: [
					{ fieldname: "bobbin_type", label: "Bobbin type", fieldtype: "Link", options: "MM Bobbin Master" },
					{ fieldname: "bobbin_qty", label: "Bobbin qty", fieldtype: "Float" },
					{ fieldname: "box_qty", label: "Box qty", fieldtype: "Float" },
				],
			},
		],
	},
	{
		slug: "inward",
		routeBase: "/inward",
		doctype: "MM Inward",
		title: "Inward",
		listTagline: "Receipts that increase roll stock (submit to post).",
		navGroup: "operations",
		isSubmittable: true,
		formSections: [
			{
				id: "in1",
				title: "Where & when",
				description: "Branch & location auto-fill from your profile — editable if you post for another site.",
				fieldnames: ["branch", "location", "posting_date"],
			},
			{
				id: "in2",
				title: "References",
				description: "Optional SO / party / challan traceability.",
				fieldnames: ["sales_order", "party", "challan_number", "veermetlon_delivery_challan", "veermetlon_job_card"],
			},
			{ id: "in3", title: "Material", fieldnames: ["item_type", "rate", "lot_number"] },
		],
		listColumns: [
			{ fieldname: "posting_date", label: "Date" },
			{ fieldname: "location", label: "Location" },
			{ fieldname: "docstatus", label: "Status" },
		],
		searchField: "lot_number",
		fields: [
			{ fieldname: "branch", label: "Branch", fieldtype: "Link", options: "MM Branch", linkFilters: [{ field: "location", fromField: "location" }] },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master", reqd: true },
			{ fieldname: "posting_date", label: "Date", fieldtype: "Date", reqd: true },
			{ fieldname: "sales_order", label: "SO number", fieldtype: "Link", options: "MM Sales Order" },
			{ fieldname: "party", label: "Party", fieldtype: "Link", options: "MM Party Master" },
			{ fieldname: "challan_number", label: "Challan number", fieldtype: "Data" },
			{ fieldname: "veermetlon_delivery_challan", label: "Veermetlon challan", fieldtype: "Link", options: "Delivery Challan" },
			{ fieldname: "veermetlon_job_card", label: "Veermetlon job card", fieldtype: "Link", options: "Job Card" },
			{ fieldname: "item_type", label: "Item type", fieldtype: "Link", options: "MM Item Master", reqd: true },
			{ fieldname: "rate", label: "Rate", fieldtype: "Currency" },
			{ fieldname: "lot_number", label: "Lot number", fieldtype: "Data", reqd: true },
		],
		childTables: [
			{
				fieldname: "items",
				label: "Inward items (rolls received)",
				childDoctype: "MM Inward Item",
				reqd: true,
				columns: [
					{ fieldname: "job_work", label: "Job Work", fieldtype: "Check" },
					{ fieldname: "challan_number", label: "Challan No", fieldtype: "Data" },
					{ fieldname: "supplier", label: "Supplier", fieldtype: "Link", options: "MM Vendor Master" },
					{ fieldname: "customer_order", label: "Customer Order", fieldtype: "Link", options: "MM Sales Order" },
					{ fieldname: "lot_number", label: "Lot", fieldtype: "Data", readOnly: true },
					{ fieldname: "item_type", label: "Item Type", fieldtype: "Select", options: "Cut\nPatti\nJari\nKasab\nRoll" },
					{ fieldname: "roll_name", label: "Roll", fieldtype: "Data" },
					{ fieldname: "color_name", label: "Color", fieldtype: "Data", reqd: true },
					{ fieldname: "cut", label: "Size", fieldtype: "Data", dependsOn: { field: "item_type", in: ["Patti"] } },
					{ fieldname: "qty_box", label: "Qty (Box)", fieldtype: "Float" },
					{ fieldname: "weight", label: "Weight (Kg)", fieldtype: "Float", reqd: true },
				],
			},
		],
	},
	{
		slug: "cutting",
		routeBase: "/cutting",
		doctype: "MM Cutting",
		title: "Cutting",
		listTagline: "Floor production that feeds SO completion %.",
		navGroup: "operations",
		isSubmittable: true,
		formSections: [
			{
				id: "cu1",
				title: "Roll & shade",
				description: "Branch & location auto-fill from your profile. Pick the source roll in stock; net weight cut is deducted from it on submit.",
				fieldnames: ["branch", "location", "posting_date", "customer_order", "source_roll", "roll_no", "shade", "cut", "status", "job_work_flag"],
			},
			{
				id: "cu2",
				title: "Totals",
				description: "Auto-calculated from the patti rows.",
				fieldnames: ["total_patti_qty", "total_net_weight"],
			},
		],
		listColumns: [
			{ fieldname: "roll_no", label: "Roll" },
			{ fieldname: "status", label: "Status" },
			{ fieldname: "total_net_weight", label: "Net Wt" },
			{ fieldname: "docstatus", label: "Doc" },
		],
		searchField: "roll_no",
		fields: [
			{ fieldname: "posting_date", label: "Date", fieldtype: "Date", reqd: true },
			{ fieldname: "customer_order", label: "Customer Order", fieldtype: "Link", options: "MM Sales Order" },
			{ fieldname: "source_roll", label: "Source Roll (stock)", fieldtype: "Link", options: "MM Roll Inventory" },
			{ fieldname: "roll_no", label: "Roll no", fieldtype: "Data", reqd: true },
			{ fieldname: "branch", label: "Branch", fieldtype: "Link", options: "MM Branch", linkFilters: [{ field: "location", fromField: "location" }] },
			{ fieldname: "location", label: "Location", fieldtype: "Link", options: "MM Location Master" },
			{ fieldname: "shade", label: "Shade", fieldtype: "Data" },
			{ fieldname: "cut", label: "Size", fieldtype: "Data" },
			{
				fieldname: "status",
				label: "Status",
				fieldtype: "Select",
				reqd: true,
				options: "Draft\nIn Progress\nCompleted",
				default: "Draft",
			},
			{ fieldname: "job_work_flag", label: "Job work", fieldtype: "Check" },
			{ fieldname: "total_patti_qty", label: "Total Patti Qty", fieldtype: "Float", readOnly: true },
			{ fieldname: "total_net_weight", label: "Total Net Weight (Kg)", fieldtype: "Float", readOnly: true },
		],
		childTables: [
			{
				fieldname: "patti_entries",
				label: "Patti entries",
				childDoctype: "MM Cutting Patti",
				reqd: true,
				columns: [
					{ fieldname: "shade", label: "Shade", fieldtype: "Data" },
					{ fieldname: "cut", label: "Size", fieldtype: "Data" },
					{ fieldname: "patti_qty", label: "Patti Qty", fieldtype: "Float", reqd: true },
					{ fieldname: "net_weight", label: "Net Weight (Kg)", fieldtype: "Float", reqd: true },
					{ fieldname: "weight_per_patti", label: "Wt / Patti", fieldtype: "Float", readOnly: true },
				],
			},
		],
	},
	{
		slug: "task-reminder",
		routeBase: "/tools/task-reminder",
		doctype: "MM Task Reminder",
		title: "Task reminders",
		listTagline: "Raven-backed recurring nudges with optional Yes/No poll to mark complete.",
		navGroup: "tools",
		formSections: [
			{
				id: "tr1",
				title: "Task & schedule",
				description: "When reminders start, optional end window, and repeat interval (hours).",
				fieldnames: ["title", "status", "from_datetime", "to_datetime", "reminder_interval_hours"],
			},
			{
				id: "tr2",
				title: "Notes",
				fieldnames: ["description"],
			},
			{
				id: "tr3",
				title: "Raven",
				description: "Configure the bot in MM Raven Task Notification Settings (Desk).",
				fieldnames: ["include_yes_no_poll"],
			},
			{
				id: "tr4",
				title: "System",
				description: "Updated by the scheduler and when the task is completed.",
				fieldnames: ["last_reminder_sent", "completed_on", "completed_by"],
			},
		],
		listColumns: [
			{ fieldname: "title", label: "Task" },
			{ fieldname: "status", label: "Status" },
			{ fieldname: "from_datetime", label: "From" },
			{ fieldname: "modified", label: "Updated" },
		],
		searchField: "title",
		fields: [
			{ fieldname: "title", label: "Task title", fieldtype: "Data", reqd: true },
			{
				fieldname: "status",
				label: "Status",
				fieldtype: "Select",
				reqd: true,
				options: "Draft\nActive\nCompleted\nCancelled",
				default: "Draft",
			},
			{ fieldname: "from_datetime", label: "Remind from", fieldtype: "Datetime", reqd: true },
			{ fieldname: "to_datetime", label: "Remind until", fieldtype: "Datetime" },
			{ fieldname: "reminder_interval_hours", label: "Interval (hours)", fieldtype: "Float", reqd: true, default: "1" },
			{ fieldname: "description", label: "Details", fieldtype: "Small Text" },
			{ fieldname: "include_yes_no_poll", label: "Include Yes/No (Raven poll)", fieldtype: "Check", default: "1" },
			{ fieldname: "last_reminder_sent", label: "Last reminder sent", fieldtype: "Datetime", readOnly: true },
			{ fieldname: "completed_on", label: "Completed on", fieldtype: "Datetime", readOnly: true },
			{ fieldname: "completed_by", label: "Completed by", fieldtype: "Link", options: "User", readOnly: true },
		],
		childTables: [
			{
				fieldname: "reminder_recipients",
				label: "Users — recurring reminders",
				childDoctype: "MM Task Reminder Recipient",
				reqd: true,
				columns: [
					{ fieldname: "user", label: "User", fieldtype: "Link", options: "User", reqd: true },
					{ fieldname: "completed_at_reminder", label: "Completed at Reminder Count", fieldtype: "Int", readOnly: true },
					{ fieldname: "completed_time", label: "Completed Time", fieldtype: "Datetime", readOnly: true },
					{ fieldname: "remark", label: "Remark", fieldtype: "Small Text", readOnly: true },
				],
			},
			{
				fieldname: "completion_recipients",
				label: "Users — notify when completed",
				childDoctype: "MM Task Reminder Completion Recipient",
				columns: [{ fieldname: "user", label: "User", fieldtype: "Link", options: "User", reqd: true }],
			},
		],
	},
];

export function getRegistry(slug: string): DocRegistryEntry | undefined {
	return DOC_REGISTRY.find((d) => d.slug === slug);
}

export function getRegistryByPath(pathname: string): DocRegistryEntry | undefined {
	return DOC_REGISTRY.find(
		(d) => pathname === d.routeBase || pathname.startsWith(`${d.routeBase}/`),
	);
}

/** A registered master (navGroup "masters") for a given Frappe doctype, if any.
 * Used to offer inline quick-create on Link fields that point at our masters. */
export function getMasterByDoctype(doctype: string): DocRegistryEntry | undefined {
	return DOC_REGISTRY.find((d) => d.doctype === doctype && d.navGroup === "masters");
}
