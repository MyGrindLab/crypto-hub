/** Settings card for the user's own OpenAI API key (used by the Advisor tab). */
import { type FormEvent, useEffect, useState } from "react";
import { api } from "./api";
import { fmtDate } from "./summary";
import type { AiKeyStatus } from "./types";

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export default function AiKeyCard() {
  const [status, setStatus] = useState<AiKeyStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** Set after a save whose key cannot use the configured model. */
  const [modelWarning, setModelWarning] = useState<string | null>(null);

  useEffect(() => {
    api<AiKeyStatus>("/ai/key").then(setStatus).catch((e) => setLoadError(errText(e)));
  }, []);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setModelWarning(null);
    try {
      const s = await api<AiKeyStatus>("/ai/key", { method: "PUT", body: { api_key: apiKey.trim() } });
      setStatus(s);
      setApiKey("");
      setEditing(false);
      if (s.model_available === false) setModelWarning(s.model);
    } catch (err) {
      setError(errText(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await api("/ai/key", { method: "DELETE" });
      setStatus((s) => s && { ...s, configured: false, key_hint: null, created_at: null });
      setModelWarning(null);
    } catch (err) {
      setError(errText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card ai-key-card">
      <h2>ChatGPT (OpenAI) key</h2>
      <p className="muted note">
        Used by the Advisor tab. Create one at platform.openai.com → API keys. It is stored encrypted and never shown
        again; usage is billed to your OpenAI account.
      </p>
      {loadError && <p className="bad note">Could not load: {loadError}</p>}
      {!status && !loadError && <p className="muted note">Loading…</p>}
      {status && (
        <>
          <div className="key-head ai-key-head">
            {status.configured ? (
              <span className="good">✓ key …{status.key_hint} · encrypted</span>
            ) : (
              <span className="muted">no key</span>
            )}
            {status.configured && status.created_at && <span className="muted">added {fmtDate(status.created_at)} UTC</span>}
            <span className="muted">model {status.model}</span>
          </div>
          {modelWarning && <p className="warn note">Saved, but your key can't use {modelWarning}: answers will fail until it can.</p>}
          {editing || !status.configured ? (
            <form onSubmit={save} className="key-form">
              <label htmlFor="openai-key">OpenAI API key</label>
              <input
                id="openai-key" type="password" placeholder="sk-…" value={apiKey}
                onChange={(e) => setApiKey(e.target.value)} required autoComplete="off" spellCheck={false}
              />
              <div className="row">
                <button type="submit" className="primary" disabled={busy}>{busy ? "Checking key…" : "Save"}</button>
                {editing && (
                  <button type="button" onClick={() => { setEditing(false); setApiKey(""); setError(null); }}>Cancel</button>
                )}
              </div>
            </form>
          ) : (
            <div className="row">
              <button onClick={() => setEditing(true)} disabled={busy}>Replace key</button>
              <button className="danger" onClick={remove} disabled={busy}>Remove</button>
            </div>
          )}
          {error && <p className="bad note">{error}</p>}
        </>
      )}
    </div>
  );
}
