import { FormEvent, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";

/** A customer types their mobile however they write it (+91 98250 12345, 098250-12345);
 * the login is stored as the bare ten digits. Anything with a letter or an @ is sent as typed. */
function loginId(raw: string): string {
	const v = raw.trim();
	if (!/^[\d\s()+-]+$/.test(v)) return v;
	const digits = v.replace(/\D/g, "");
	return digits.length > 10 && /^(91|0)/.test(digits) ? digits.slice(-10) : digits;
}

const FRIENDLY: Record<string, string> = {
	"Invalid login credentials": "That mobile number / email or password is not right.",
	"User disabled or missing": "This login is turned off. Please call Mahaveer Metalic.",
	"Incomplete login details": "Enter your mobile number (or email) and password.",
};

export default function Login() {
	const loc = useLocation();
	const from = (loc.state as { from?: string } | null)?.from || "/";
	const [usr, setUsr] = useState("");
	const [pwd, setPwd] = useState("");
	const [err, setErr] = useState<string | null>(null);
	const [loading, setLoading] = useState(false);

	const win = window as Window & { frappe?: { boot?: { user?: { name?: string } } } };
	const loggedIn = win.frappe?.boot?.user?.name && win.frappe.boot.user.name !== "Guest";
	if (loggedIn) {
		return <Navigate to={from} replace />;
	}

	async function onSubmit(e: FormEvent) {
		e.preventDefault();
		setErr(null);
		setLoading(true);
		try {
			const form = new URLSearchParams();
			form.append("usr", loginId(usr));
			form.append("pwd", pwd);
			const res = await fetch("/api/method/login", {
				method: "POST",
				credentials: "include",
				headers: { "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8" },
				body: form.toString(),
			});
			if (res.ok) {
				window.location.href = "/mahaveermetalic";
				return;
			}
			const data = (await res.json().catch(() => ({}))) as { message?: string };
			setErr(FRIENDLY[data?.message || ""] || data?.message || "Login failed");
		} catch {
			setErr("Login failed");
		} finally {
			setLoading(false);
		}
	}

	return (
		<div className="mm-login-wrap">
			<div className="mm-login-card">
				<img className="mm-login-mark" src="/assets/mahaveermetalic/mahaveermetalic/icon.svg" alt="" width={48} height={48} />
				<h2>Mahaveer Metalic LLP</h2>
				<p className="mm-muted">Sign in with your mobile number (or email) and the password Mahaveer Metalic gave you.</p>
				<form className="mm-login-form" onSubmit={onSubmit}>
					<label className="mm-field">
						<span className="mm-field-label">Mobile number or email</span>
						<input
							className="mm-input"
							value={usr}
							onChange={(e) => setUsr(e.target.value)}
							autoComplete="username"
							autoCapitalize="none"
							autoCorrect="off"
							spellCheck={false}
							required
						/>
					</label>
					<label className="mm-field">
						<span className="mm-field-label">Password</span>
						<input
							className="mm-input"
							type="password"
							value={pwd}
							onChange={(e) => setPwd(e.target.value)}
							autoComplete="current-password"
							required
						/>
					</label>
					{err && <p className="mm-error">{err}</p>}
					<button type="submit" className="mm-btn-primary mm-login-submit" disabled={loading}>
						{loading ? "Signing in…" : "Sign in"}
					</button>
				</form>
			</div>
		</div>
	);
}
