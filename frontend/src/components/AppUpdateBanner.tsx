import { useEffect, useState } from "react";
import { RefreshCw, X } from "lucide-react";

/**
 * "A NEW VERSION IS READY". Floor PCs and installed phones keep the app open for days, and
 * after a deploy they went on running yesterday's screens until somebody happened to
 * refresh — the automatic Challan ID only reached the floor that way. The page compares
 * the ?v= it was loaded with against the server's, on focus and every few minutes, and
 * OFFERS a reload. It never reloads by itself: a production voucher half keyed in would
 * be lost.
 */

const VERSION_API = "/api/method/mahaveermetalic.www.mahaveermetalic.app_version";
const EVERY_MS = 10 * 60 * 1000;

/** The version this page was loaded with, off the bundle's own ?v= (www/mahaveermetalic.html). */
function loadedVersion(): string | null {
  const s = document.querySelector<HTMLScriptElement>('script[src*="/mahaveermetalic/assets/index.js"]');
  if (!s) return null;
  try {
    return new URL(s.src).searchParams.get("v");
  } catch {
    return null;
  }
}

export default function AppUpdateBanner() {
  const [ready, setReady] = useState(false);
  const [later, setLater] = useState(false);

  useEffect(() => {
    const mine = loadedVersion();
    if (!mine) return; // the dev server: nothing to compare against
    let stopped = false;
    async function check() {
      if (stopped || document.visibilityState === "hidden") return;
      try {
        const r = await fetch(VERSION_API, { credentials: "same-origin", headers: { Accept: "application/json" } });
        if (!r.ok) return;
        const v = (await r.json())?.message;
        if (typeof v === "string" && v && v !== mine) setReady(true);
      } catch { /* offline: ask again next time */ }
    }
    const onVisible = () => { if (document.visibilityState === "visible") void check(); };
    const timer = window.setInterval(() => void check(), EVERY_MS);
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    void check();
    return () => {
      stopped = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, []);

  if (!ready || later) return null;
  return (
    <div className="mm-update" role="status">
      <RefreshCw size={16} aria-hidden />
      <span>A new version of the app is ready.</span>
      <button type="button" className="mm-update-btn" onClick={() => window.location.reload()}>Reload</button>
      <button type="button" className="mm-update-x" aria-label="Remind me later" title="Later" onClick={() => setLater(true)}>
        <X size={15} />
      </button>
    </div>
  );
}
