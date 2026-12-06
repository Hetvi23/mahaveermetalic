import { useEffect, useState } from "react";
import { useFrappeGetCall, useFrappePostCall } from "frappe-react-sdk";
import { Copy, Eye, EyeOff, KeyRound, MessageCircle, Smartphone } from "lucide-react";
import { toast } from "@/components/Toaster";
import { extractErrorMessage } from "@/utils/frappeError";
import { isAdmin } from "@/utils/roles";

const API = "mahaveermetalic.mahaveer_metallic.api.party";

type Login = {
	user: string;
	email: string | null;
	mobile: string | null;
	login_id: string;
	enabled: boolean;
	last_login: string | null;
	last_active: string | null;
};
type Info = {
	login: Login | null;
	suggested_mobile: string | null;
	suggested_email: string | null;
	app_orders: number;
	mobile_login: boolean;
};

function appUrl() {
	return `${window.location.origin}/mahaveermetalic`;
}

function when(v: string | null) {
	if (!v) return "never";
	const d = new Date(v.replace(" ", "T"));
	if (Number.isNaN(d.getTime())) return v;
	return d.toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
}

/** The sign-in note for the customer, as it would be sent on WhatsApp. */
function signInText(partyName: string, loginId: string, password?: string) {
	const lines = [
		`Hello ${partyName},`,
		"",
		"You can now see your orders, deliveries and bobbins, and place new orders, in the Mahaveer Metalic app.",
		"",
		`Open: ${appUrl()}`,
		`Login: ${loginId}`,
	];
	if (password) lines.push(`Password: ${password}`);
	lines.push("", "On your phone, open the link in Chrome and tap \"Install app\" (iPhone: Share, then Add to Home Screen).");
	return lines.join("\n");
}

/**
 * Party screen: the customer's way into the app. Admin gives a login (mobile number and a
 * password they choose), changes the password, or turns it off; everyone else sees whether
 * the customer has one.
 */
export default function CustomerLoginPanel({ party, partyName }: { party: string; partyName: string }) {
	const admin = isAdmin();
	const { data, mutate, isLoading } = useFrappeGetCall<{ message: Info }>(`${API}.customer_login`, { party }, `cust-login-${party}`);
	const { call: save, loading: saving } = useFrappePostCall<{ message: Info }>(`${API}.save_customer_login`);
	const { call: setEnabled, loading: toggling } = useFrappePostCall<{ message: Info }>(`${API}.set_customer_login_enabled`);

	const info = data?.message;
	const login = info?.login ?? null;
	const [open, setOpen] = useState(false);
	const [mobile, setMobile] = useState("");
	const [email, setEmail] = useState("");
	const [pwd, setPwd] = useState("");
	const [show, setShow] = useState(false);
	const [err, setErr] = useState<string | null>(null);
	// The password just set, kept only until the panel closes, so it can go out on WhatsApp once.
	const [sent, setSent] = useState<{ loginId: string; password: string } | null>(null);

	useEffect(() => {
		setOpen(false);
		setSent(null);
		setErr(null);
		setPwd("");
	}, [party]);

	function startForm() {
		setMobile(login?.mobile || info?.suggested_mobile || "");
		setEmail(login?.email || info?.suggested_email || "");
		setPwd("");
		setErr(null);
		setSent(null);
		setOpen(true);
	}

	async function onSave() {
		setErr(null);
		const isNew = !login;
		if (isNew && !mobile.trim() && !email.trim()) return setErr("Enter the customer's mobile number.");
		if (isNew && !pwd) return setErr("Set a password for the customer.");
		try {
			const res = await save({ party, mobile, email: isNew ? email : undefined, password: pwd || undefined });
			const next = res?.message;
			await mutate({ message: next as Info }, false);
			const loginId = next?.login?.login_id || mobile || email;
			if (pwd) setSent({ loginId, password: pwd });
			setOpen(false);
			setPwd("");
			toast(isNew ? "App login ready." : "Login updated.");
		} catch (e) {
			setErr(extractErrorMessage(e));
		}
	}

	async function onToggle() {
		if (!login) return;
		const turnOff = login.enabled;
		if (turnOff && !window.confirm(`Turn off app access for ${partyName}? They will be signed out on every phone.`)) return;
		try {
			const res = await setEnabled({ party, enabled: turnOff ? 0 : 1 });
			await mutate({ message: res?.message as Info }, false);
			toast(turnOff ? "App access turned off." : "App access turned on.");
		} catch (e) {
			toast(extractErrorMessage(e), "error");
		}
	}

	function share(loginId: string, password?: string) {
		const text = signInText(partyName, loginId, password);
		const to = (login?.mobile || mobile || "").replace(/\D/g, "");
		const url = `https://wa.me/${to ? `91${to.slice(-10)}` : ""}?text=${encodeURIComponent(text)}`;
		window.open(url, "_blank", "noopener");
	}

	async function copy(loginId: string, password?: string) {
		try {
			await navigator.clipboard.writeText(signInText(partyName, loginId, password));
			toast("Copied.");
		} catch {
			toast("Could not copy on this device.", "error");
		}
	}

	return (
		<section className="mm-cl" aria-label="Customer app login">
			<div className="mm-cl-head">
				<Smartphone size={16} aria-hidden />
				<h3>Customer app login</h3>
				{login && <span className={login.enabled ? "mm-pill-ok" : "mm-pill mm-pill-muted"}>{login.enabled ? "Active" : "Off"}</span>}
			</div>

			{isLoading && !info && <p className="mm-muted mm-cl-line">Loading…</p>}

			{info && !login && !open && (
				<>
					<p className="mm-muted mm-cl-line">
						No login yet. With one, this customer can see their orders, deliveries and bobbins, and place orders from their phone.
					</p>
					{admin ? (
						<button type="button" className="mm-btn-secondary mm-btn-compact" onClick={startForm}>
							<KeyRound size={14} /> Give app login
						</button>
					) : (
						<p className="mm-muted mm-cl-line">Ask Admin to give one.</p>
					)}
				</>
			)}

			{login && !open && (
				<>
					<dl className="mm-cl-facts">
						<div>
							<dt>Signs in with</dt>
							<dd>{login.login_id}</dd>
						</div>
						{login.email && login.mobile && (
							<div>
								<dt>Email</dt>
								<dd>{login.email}</dd>
							</div>
						)}
						<div>
							<dt>Last sign-in</dt>
							<dd>{when(login.last_login)}</dd>
						</div>
						<div>
							<dt>Orders from app</dt>
							<dd>{info?.app_orders ?? 0}</dd>
						</div>
					</dl>
					<div className="mm-cl-actions">
						<button type="button" className="mm-btn-secondary mm-btn-compact" onClick={() => share(login.login_id, sent?.password)}>
							<MessageCircle size={14} /> {sent ? "Send login on WhatsApp" : "Send app link"}
						</button>
						<button type="button" className="mm-btn-secondary mm-btn-compact" onClick={() => void copy(login.login_id, sent?.password)}>
							<Copy size={14} /> Copy
						</button>
						{admin && (
							<>
								<button type="button" className="mm-btn-secondary mm-btn-compact" onClick={startForm}>
									<KeyRound size={14} /> Change password
								</button>
								<button
									type="button"
									className={login.enabled ? "mm-btn-ghost mm-btn-compact" : "mm-btn-secondary mm-btn-compact"}
									disabled={toggling}
									onClick={() => void onToggle()}
								>
									{login.enabled ? "Turn off" : "Turn on"}
								</button>
							</>
						)}
					</div>
					{sent && <p className="mm-cl-hint">The password is shown to you only now. Send it to the customer before you leave this record.</p>}
				</>
			)}

			{open && admin && (
				<div className="mm-cl-form">
					<label className="mm-field">
						<span className="mm-field-label">Mobile number (they sign in with this)</span>
						<input
							className="mm-input"
							inputMode="tel"
							autoComplete="off"
							placeholder="10-digit mobile"
							value={mobile}
							onChange={(e) => setMobile(e.target.value)}
						/>
					</label>
					{!login && (
						<label className="mm-field">
							<span className="mm-field-label">Email (optional, also works to sign in)</span>
							<input className="mm-input" type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} />
						</label>
					)}
					<label className="mm-field">
						<span className="mm-field-label">{login ? "New password (leave empty to keep)" : "Password"}</span>
						<div className="mm-cl-pwd">
							<input
								className="mm-input"
								type={show ? "text" : "password"}
								autoComplete="new-password"
								value={pwd}
								onChange={(e) => setPwd(e.target.value)}
								onKeyDown={(e) => {
									if (e.key === "Enter") void onSave();
								}}
							/>
							<button type="button" className="mm-icon-btn" onClick={() => setShow((s) => !s)} aria-label={show ? "Hide password" : "Show password"}>
								{show ? <EyeOff size={16} /> : <Eye size={16} />}
							</button>
						</div>
						<span className="mm-cl-hint">At least 8 characters, not easy to guess (no names or 12345).</span>
					</label>
					{err && <p className="mm-error">{err}</p>}
					<div className="mm-cl-actions">
						<button type="button" className="mm-btn-primary mm-btn-compact" disabled={saving} onClick={() => void onSave()}>
							{saving ? "Saving…" : login ? "Save" : "Create login"}
						</button>
						<button type="button" className="mm-btn-secondary mm-btn-compact" onClick={() => setOpen(false)}>
							Cancel
						</button>
					</div>
				</div>
			)}

			{info && !info.mobile_login && (
				<p className="mm-cl-hint">Sign-in by mobile number is not switched on for this site yet; the customer can use the email.</p>
			)}
		</section>
	);
}
