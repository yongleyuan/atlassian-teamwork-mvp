"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { Card, ErrorBox } from "@/components/ui";
import { api } from "@/lib/api";

export default function RegisterPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [needsVerification, setNeedsVerification] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ verification_required: boolean }>("/api/auth/register", {
        json: { email, password, display_name: name },
      });
      if (r.verification_required) setNeedsVerification(true);
      else router.replace("/login?registered=1");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <Card title="Create your account">
          {needsVerification ? (
            <div className="alert alert-ok">Check your inbox for a verification link (valid for 24 hours).</div>
          ) : (
            <>
              <ErrorBox error={error} />
              <form className="stack" onSubmit={submit}>
                <label>
                  Name
                  <input value={name} onChange={(e) => setName(e.target.value)} maxLength={200} style={{ width: "100%" }} />
                </label>
                <label>
                  E-mail
                  <input type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} style={{ width: "100%" }} />
                </label>
                <label>
                  Password <span className="muted small">(at least 10 characters)</span>
                  <input type="password" required minLength={10} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} style={{ width: "100%" }} />
                </label>
                <button className="primary" disabled={busy}>
                  {busy ? "Creating…" : "Create account"}
                </button>
              </form>
            </>
          )}
          <p className="muted small">
            Already registered? <Link href="/login">Sign in</Link>
          </p>
        </Card>
      </div>
    </div>
  );
}
