"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { Card } from "@/components/ui";
import { api } from "@/lib/api";

function Verify() {
  const params = useSearchParams();
  const router = useRouter();
  const [message, setMessage] = useState("Verifying…");
  const done = useRef(false);

  useEffect(() => {
    if (done.current) return;
    done.current = true;
    const token = params.get("token");
    if (!token) {
      setMessage("Missing verification token.");
      return;
    }
    // Remove the token from the address bar / history immediately.
    window.history.replaceState(null, "", "/verify-email");
    api("/api/auth/verify-email", { json: { token } })
      .then(() => router.replace("/login?verified=1"))
      .catch((e) => setMessage((e as Error).message));
  }, [params, router]);

  return (
    <div className="auth-page">
      <div className="auth-card">
        <Card title="E-mail verification">
          <p>{message}</p>
          <Link href="/login">Back to sign in</Link>
        </Card>
      </div>
    </div>
  );
}

export default function VerifyEmailPage() {
  return (
    <Suspense>
      <Verify />
    </Suspense>
  );
}
