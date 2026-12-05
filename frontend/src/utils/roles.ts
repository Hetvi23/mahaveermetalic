/**
 * Who is signed in, and what that lets them change.
 *
 * The roles come off the Frappe boot payload that main.tsx puts on `window.frappe`, so
 * this is a read of what the server already said — never a decision. Every rule these
 * helpers gate is ALSO enforced on the server: hiding a control is a courtesy to the
 * operator, not a permission, and a screen is not a place to keep anybody honest.
 */

function roles(): string[] {
  return (
    (window as unknown as { frappe?: { boot?: { user?: { roles?: string[] } } } }).frappe?.boot
      ?.user?.roles ?? []
  );
}

/** True for the people who may override what the shop has configured. */
export function isAdmin(): boolean {
  const r = roles();
  return r.includes("Administrator") || r.includes("System Manager") || r.includes("MM Admin");
}

/** Shown on a control a non-admin cannot use (Hetvi, 2026-12-05: "only admin can delete
 *  and edit"). Accountant and Production see everything and add new entries. */
export const ADMIN_ONLY = "Only Admin can change or delete an entry once it is saved";

export function hasRole(role: string): boolean {
  return roles().includes(role);
}
