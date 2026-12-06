import { useEffect, useMemo, useRef, useState } from "react";
import {
  useFrappeCreateDoc,
  useFrappeDeleteDoc,
  useFrappeGetCall,
  useFrappeGetDoc,
  useFrappeGetDocList,
  useFrappeUpdateDoc,
} from "frappe-react-sdk";
import { Search, Trash2, X } from "lucide-react";
import type { DocRegistryEntry } from "@/config/registry";
import { extractErrorMessage } from "@/utils/frappeError";
import { ADMIN_ONLY, isAdmin } from "@/utils/roles";
import { DocFields, buildPayload, validatePayload, emptyChildRow } from "./DocFormPage";
import type { ChildRow } from "@/components/ChildTableEditor";
import CustomerLoginPanel from "@/components/CustomerLoginPanel";

function blankValues(meta: DocRegistryEntry): Record<string, unknown> {
  const init: Record<string, unknown> = {};
  for (const f of meta.fields) {
    if (f.default !== undefined) init[f.fieldname] = f.default;
    else if (f.fieldtype === "Check") init[f.fieldname] = 0;
    else init[f.fieldname] = "";
  }
  return init;
}
function blankChildren(meta: DocRegistryEntry): Record<string, ChildRow[]> {
  const c: Record<string, ChildRow[]> = {};
  for (const t of meta.childTables || []) c[t.fieldname] = [emptyChildRow(t.columns)];
  return c;
}

/**
 * Combined master screen: entry form (left) + live list (right) on one full-width
 * page. Selecting a row edits it in place — no redirect to a separate form route.
 */
export default function MasterWorkspace({ meta }: { meta: DocRegistryEntry }) {
  const [selected, setSelected] = useState<string | null>(null);
  // A saved master is Admin's to change or delete (Hetvi, 2026-12-05); Add stays open.
  const viewOnly = !!selected && !isAdmin();
  const [values, setValues] = useState<Record<string, unknown>>(() => blankValues(meta));
  const [children, setChildren] = useState<Record<string, ChildRow[]>>(() => blankChildren(meta));
  const [formError, setFormError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const hydrated = useRef<string | null>(null);

  const listFields = useMemo(() => {
    const cols = meta.listColumns.map((c) => c.fieldname);
    return cols.includes("name") ? cols : [...cols, "name"];
  }, [meta.listColumns]);

  const filters = useMemo(() => {
    if (!q.trim() || !meta.searchField) return undefined;
    return [[meta.searchField, "like", `%${q.trim()}%`]] as unknown as undefined;
  }, [q, meta.searchField]);

  // Two ways to fill the list, exactly one of them live (a null SWR key switches a hook off):
  // the doctype's own get_list, or — where search must reach a child table — the master's
  // own listMethod, which is handed the typed text and returns the rows ready to show.
  const docList = useFrappeGetDocList<Record<string, unknown>>(
    meta.doctype,
    { fields: listFields, filters, limit: 200, orderBy: { field: "modified", order: "desc" } },
    meta.listMethod ? null : undefined,
  );
  const methodList = useFrappeGetCall<{ message: Record<string, unknown>[] }>(
    meta.listMethod ?? "",
    { q: q.trim() },
    meta.listMethod ? `master-list-${meta.slug}-${q.trim()}` : null,
  );
  const rows = meta.listMethod ? methodList.data?.message : docList.data;
  const isLoading = meta.listMethod ? methodList.isLoading : docList.isLoading;
  const mutate = meta.listMethod ? methodList.mutate : docList.mutate;

  const { data: doc } = useFrappeGetDoc<Record<string, unknown>>(meta.doctype, selected || undefined);
  const { createDoc, loading: creating } = useFrappeCreateDoc();
  const { updateDoc, loading: updating } = useFrappeUpdateDoc();
  const { deleteDoc, loading: deleting } = useFrappeDeleteDoc();

  // Hydrate the form when a record is selected and its doc arrives.
  useEffect(() => {
    if (!selected) return;
    if (!doc || String(doc.name) !== selected) return;
    const stamp = `${String(doc.name)}:${String(doc.modified)}`;
    if (hydrated.current === stamp) return;
    hydrated.current = stamp;
    const next: Record<string, unknown> = {};
    for (const f of meta.fields) next[f.fieldname] = doc[f.fieldname] !== undefined ? doc[f.fieldname] : "";
    setValues(next);
    const cnext: Record<string, ChildRow[]> = {};
    for (const t of meta.childTables || []) {
      const arr = (doc[t.fieldname] as ChildRow[] | undefined) || [];
      cnext[t.fieldname] = arr.length ? arr.map((r) => ({ ...r })) : [emptyChildRow(t.columns)];
    }
    setChildren(cnext);
  }, [doc, selected, meta]);

  function setField(fn: string, v: unknown) {
    setValues((prev) => ({ ...prev, [fn]: v }));
  }

  function resetToNew() {
    setSelected(null);
    hydrated.current = null;
    setValues(blankValues(meta));
    setChildren(blankChildren(meta));
    setFormError(null);
  }

  async function onSave() {
    setFormError(null);
    setFlash(null);
    const payload = buildPayload(meta, values, children, selected || undefined);
    const err = validatePayload(meta, payload);
    if (err) {
      setFormError(err);
      return;
    }
    try {
      if (selected) {
        await updateDoc(meta.doctype, selected, payload);
        hydrated.current = null;
        setFlash("Saved.");
      } else {
        await createDoc(meta.doctype, payload);
        resetToNew();
        setFlash("Added.");
      }
      await mutate();
    } catch (e) {
      setFormError(extractErrorMessage(e));
    }
  }

  async function onDelete() {
    if (!selected) return;
    if (!window.confirm(`Delete ${selected}? This cannot be undone.`)) return;
    setFormError(null);
    try {
      await deleteDoc(meta.doctype, selected);
      resetToNew();
      setFlash("Deleted.");
      await mutate();
    } catch (e) {
      setFormError(extractErrorMessage(e));
    }
  }

  const busy = creating || updating || deleting;
  const list = rows ?? [];

  return (
    <div className="mm-ws">
      <header className="mm-ws-head">
        <div>
          <h1 className="mm-page-title">{meta.title}</h1>
          {meta.listTagline && <p className="mm-page-sub">{meta.listTagline}</p>}
        </div>
      </header>

      <div className="mm-ws-grid">
        {/* LEFT — entry / edit form */}
        <section className="mm-card mm-ws-form">
          <div className="mm-ws-form-head">
            <h2 className="mm-panel-title">{selected ? (viewOnly ? "Record" : "Editing record") : "Add new"}</h2>
            {selected && (
              <button type="button" className="mm-btn-secondary mm-btn-compact" onClick={resetToNew} title="Close edit — back to add new">
                <X size={14} /> Close
              </button>
            )}
          </div>

          {formError && <p className="mm-error">{formError}</p>}
          {viewOnly && <p className="mm-muted" style={{ margin: "0 0 0.6rem" }}>View only. {ADMIN_ONLY}.</p>}

          <DocFields
            meta={meta}
            values={values}
            setField={setField}
            childRows={children}
            setChildRows={setChildren}
            readOnlyForm={viewOnly}
            docstatus={0}
            compact
          />

          <div className="mm-ws-form-actions">
            {!viewOnly && (
              <button type="button" className="mm-btn-primary" disabled={busy} onClick={() => void onSave()}>
                {busy ? "Saving…" : selected ? "Save changes" : "Add"}
              </button>
            )}
            {selected && !viewOnly && (
              <button type="button" className="mm-btn-danger" disabled={busy} onClick={() => void onDelete()}>
                <Trash2 size={14} /> Delete
              </button>
            )}
            {flash && <span className="mm-ws-flash">{flash}</span>}
          </div>

          {meta.slug === "party" && selected && (
            <CustomerLoginPanel party={selected} partyName={String(values.party_name || selected)} />
          )}
        </section>

        {/* RIGHT — live list */}
        <section className="mm-card mm-ws-list">
          <div className="mm-ws-list-head">
            {meta.searchField ? (
              <div className="mm-search-wrap">
                <Search size={15} className="mm-search-icon" aria-hidden />
                <input
                  className="mm-input mm-search-pill"
                  placeholder={meta.searchPlaceholder ?? `Search ${meta.searchField.replace(/_/g, " ")}…`}
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                />
              </div>
            ) : (
              <span className="mm-muted">All records</span>
            )}
            <span className="mm-pill mm-pill-muted">{isLoading ? "…" : `${list.length}`}</span>
          </div>

          <div className="mm-table-scroll mm-ws-table-scroll">
            <table className="mm-table mm-table-hover">
              <thead>
                <tr>
                  {meta.listColumns.map((c) => (
                    <th key={c.fieldname}>{c.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {list.map((row) => {
                  const name = String(row.name);
                  return (
                    <tr
                      key={name}
                      className={`mm-ws-row ${selected === name ? "mm-ws-row-active" : ""}`}
                      onClick={() => {
                        setSelected(name);
                        setFlash(null);
                        setFormError(null);
                      }}
                    >
                      {meta.listColumns.map((c) => (
                        <td key={c.fieldname}>{fmt(row[c.fieldname])}</td>
                      ))}
                    </tr>
                  );
                })}
                {!isLoading && list.length === 0 && (
                  <tr>
                    <td colSpan={meta.listColumns.length} className="mm-empty">
                      No records yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}

function fmt(v: unknown) {
  if (v == null || v === "") return "—";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}
