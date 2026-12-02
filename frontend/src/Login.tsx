import { type FormEvent, useEffect, useState } from "react";
import { api, session } from "./api";

export default function Login({ onLogin }: { onLogin: (username: string) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [canRegister, setCanRegister] = useState(true);

  useEffect(() => {
    api<{ registration: boolean }>("/auth/config").then((c) => setCanRegister(c.registration)).catch(() => {});
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ token: string; username: string }>(`/auth/${mode}`, {
        method: "POST", body: { username, password },
      });
      session.save(res.token);
      onLogin(res.username);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="login">
      <form onSubmit={submit} className="card">
        <h1>Crypto Hub</h1>
        <p className="muted">{mode === "login" ? "Sign in to your portfolio" : "Create an account: each account has its own keys and portfolio"}</p>
        <label>
          Username
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required minLength={3} />
        </label>
        <label>
          Password
          <input
            type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={8}
            autoComplete={mode === "login" ? "current-password" : "new-password"}
          />
        </label>
        {error && <p className="bad">{error}</p>}
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "…" : mode === "login" ? "Sign in" : "Create account"}
        </button>
        {(canRegister || mode === "register") && <button type="button" className="link" onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(null); }}>
          {mode === "login" ? "No account yet? Create one" : "Have an account? Sign in"}
        </button>}
      </form>
    </main>
  );
}
