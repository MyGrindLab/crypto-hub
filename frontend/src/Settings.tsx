import { type FormEvent, useEffect, useState } from "react";
import { api, session } from "./api";
import { fmtLocalTime } from "./summary";
import type { ExchangeStatus, KeyStatus } from "./types";

/** How to create a read-only key, per exchange. Menu names drift; the permission advice is what matters. */
const GUIDES: Record<string, { url: string; steps: string[]; note?: string }> = {
  binance: {
    url: "https://www.binance.com/en/my/settings/api-management",
    steps: [
      "Profile → API Management → Create API → System generated.",
      "Name it (e.g. crypto-hub) and confirm with 2FA.",
      "Edit restrictions: keep only “Enable Reading”. Leave trading, margin, futures, withdrawals and transfers off.",
      "Optional: restrict access to your IP.",
      "Copy the API key and the Secret: the secret is shown only once.",
    ],
  },
  okx: {
    url: "https://www.okx.com/account/my-api",
    steps: [
      "Profile → API keys → Create API key (“API trading”).",
      "Name it and set a passphrase: you will paste it here too.",
      "Permissions: tick only “Read”. Leave “Trade” and “Withdraw” off.",
      "Optional: bind your IP address.",
      "Copy the API key, the Secret key and your passphrase.",
    ],
  },
  bybit: {
    url: "https://www.bybit.com/app/user/api-management",
    steps: [
      "Profile → API → Create New Key → System-generated API keys → API Transaction.",
      "Name it and choose “Read-Only”.",
      "Tick the read scopes: Unified Trading (orders, trades), Assets (wallet, exchange history) and Earn.",
      "Confirm with 2FA, then copy the API key and Secret.",
    ],
    note: "Keys without an IP restriction expire after 3 months: replace the key here when it does.",
  },
};

function Guide({ exchange }: { exchange: string }) {
  const g = GUIDES[exchange];
  if (!g) return null;
  return (
    <div className="info-box">
      <ol>{g.steps.map((s) => <li key={s}>{s}</li>)}</ol>
      {g.note && <p className="note">{g.note}</p>}
      <p className="note">
        <a href={g.url} target="_blank" rel="noreferrer">Open {exchange} API management ↗</a>
        {" "}· menu names can differ slightly between app versions.
      </p>
    </div>
  );
}

function KeyForm({ k, onSaved }: { k: KeyStatus; onSaved: () => void }) {
  const [apiKey, setApiKey] = useState("");
  const [secret, setSecret] = useState("");
  const [passphrase, setPassphrase] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/keys/${k.exchange}`, {
        method: "PUT", body: { api_key: apiKey.trim(), secret: secret.trim(), passphrase: passphrase || null },
      });
      setApiKey(""); setSecret(""); setPassphrase("");
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={save} className="key-form">
      <input placeholder="API key" value={apiKey} onChange={(e) => setApiKey(e.target.value)} required autoComplete="off" />
      <input placeholder="Secret" type="password" value={secret} onChange={(e) => setSecret(e.target.value)} required autoComplete="off" />
      {k.needs_passphrase && (
        <input placeholder="Passphrase" type="password" value={passphrase} onChange={(e) => setPassphrase(e.target.value)} required autoComplete="off" />
      )}
      <button type="submit" className="primary" disabled={busy}>{busy ? "Checking key…" : k.configured ? "Replace key" : "Save key"}</button>
      {error && <p className="bad">{error}</p>}
    </form>
  );
}

/** Changes the account password; the backend signs out every other session. */
function ChangePassword() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setDone(false);
    if (next !== confirm) { setError("Passwords don't match"); return; }
    if (next === current) { setError("New password must be different from the current one"); return; }
    setBusy(true);
    setError(null);
    try {
      await api("/me/password", { method: "POST", body: { current_password: current, new_password: next } });
      setCurrent(""); setNext(""); setConfirm("");
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card">
      <h2>Change password</h2>
      <form onSubmit={submit} className="key-form">
        <input type="password" placeholder="Current password" aria-label="Current password" value={current}
          onChange={(e) => setCurrent(e.target.value)} required autoComplete="current-password" />
        <input type="password" placeholder="New password" aria-label="New password" value={next}
          onChange={(e) => setNext(e.target.value)} required minLength={8} autoComplete="new-password" />
        <input type="password" placeholder="Confirm new password" aria-label="Confirm new password" value={confirm}
          onChange={(e) => setConfirm(e.target.value)} required minLength={8} autoComplete="new-password" />
        <button type="submit" className="primary" disabled={busy}>{busy ? "Changing…" : "Change password"}</button>
        {error && <p className="bad" role="alert">{error}</p>}
        {done && <p className="good" role="status">Password changed. Other devices were signed out.</p>}
      </form>
    </div>
  );
}

/** Deletes the account and all its data, after the password is typed again. */
function DeleteAccount({ onDeleted }: { onDeleted: () => void }) {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/me", { method: "DELETE", body: { password } });
      session.clear();
      onDeleted();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  return (
    <div className="card danger-zone">
      <h2>Delete account</h2>
      <p className="muted note">Removes your account, your API keys and all stored history from this server. It cannot be undone.</p>
      {open ? (
        <form onSubmit={submit} className="key-form">
          <input type="password" placeholder="Your password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" />
          <div className="row">
            <button type="submit" className="danger" disabled={busy}>{busy ? "Deleting…" : "Delete my account"}</button>
            <button type="button" onClick={() => { setOpen(false); setPassword(""); setError(null); }}>Cancel</button>
          </div>
          {error && <p className="bad">{error}</p>}
        </form>
      ) : (
        <button className="danger" onClick={() => setOpen(true)}>Delete account…</button>
      )}
    </div>
  );
}

export default function Settings({ statuses, onChanged, onAccountDeleted }: {
  statuses: ExchangeStatus[]; onChanged: () => void; onAccountDeleted: () => void;
}) {
  const [keys, setKeys] = useState<KeyStatus[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const load = () => api<KeyStatus[]>("/keys").then(setKeys).catch(() => {});
  useEffect(() => void load(), []);

  const remove = async (exchange: string) => {
    await api(`/keys/${exchange}`, { method: "DELETE" });
    await load();
    onChanged();
  };

  return (
    <section>
      <h2>Exchange API keys</h2>
      <div className="info-box security">
        <p><strong>🔒 Your keys are safe to add</strong></p>
        <ul>
          <li><strong>Read-only enforced.</strong> Before a key is saved, the exchange is asked what the key may do. A key
            that can trade, transfer or withdraw is refused. This is checked again on every sync, so a key widened later
            stops syncing.</li>
          <li><strong>Encrypted at rest.</strong> Key, secret and passphrase are encrypted (Fernet: AES-128 + HMAC) before
            they reach the database, and are never sent back to the browser. Only the last 4 characters are shown.</li>
          <li><strong>Private to your account.</strong> Your keys and data are used only for your portfolio.</li>
        </ul>
        <p className="note muted">The first sync loads up to 5 years of history (about a minute); later syncs only fetch what is new.</p>
      </div>
      <div className="key-list">
        {keys.map((k) => {
          const st = statuses.find((s) => s.name === k.exchange);
          return (
            <div key={k.exchange} className="card">
              <div className="key-head">
                <strong className="upper">{k.exchange}</strong>
                <button
                  className={`info-btn ${info === k.exchange ? "on" : ""}`}
                  onClick={() => setInfo(info === k.exchange ? null : k.exchange)}
                  aria-expanded={info === k.exchange}
                  title="How to create a read-only key"
                >
                  i
                </button>
                {k.configured ? (
                  <span className="good">✓ key …{k.key_hint} · read-only · encrypted</span>
                ) : (
                  <span className="muted">no key</span>
                )}
                {st?.last_sync && <span className="muted">last sync {fmtLocalTime(st.last_sync)}</span>}
              </div>
              {info === k.exchange && <Guide exchange={k.exchange} />}
              {st?.error && <p className="bad note">{st.error}</p>}
              {editing === k.exchange || !k.configured ? (
                <KeyForm k={k} onSaved={() => { setEditing(null); load(); onChanged(); }} />
              ) : (
                <div className="row">
                  <button onClick={() => setEditing(k.exchange)}>Replace key</button>
                  <button className="danger" onClick={() => remove(k.exchange)} title="Stored history is kept">Remove key</button>
                </div>
              )}
            </div>
          );
        })}
      </div>
      <ChangePassword />
      <DeleteAccount onDeleted={onAccountDeleted} />
    </section>
  );
}
