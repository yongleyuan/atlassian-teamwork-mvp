"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, type ReactNode, useContext, useEffect, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { Me } from "@/lib/types";

const NAV = [
  { href: "/", label: "Dashboard" },
  { href: "/search", label: "Search" },
  { href: "/assistant", label: "Assistant" },
  { href: "/graph", label: "Graph" },
  { href: "/sources", label: "Sources" },
  { href: "/traces", label: "Telemetry" },
];

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);

/** Authenticated layout: resolves the session, redirects to /login when signed out. */
export default function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [me, setMe] = useState<Me | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");

  useEffect(() => {
    api<Me>("/api/auth/me")
      .then((u) => {
        setMe(u);
        setState("ready");
      })
      .catch((e) => {
        if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
          router.replace(`/login?next=${encodeURIComponent(pathname)}`);
        } else setState("error");
      });
  }, [router, pathname]);

  async function logout() {
    await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
    router.replace("/login");
  }

  if (state === "loading") return <div className="center muted">Loading…</div>;
  if (state === "error") return <div className="center">The API is unreachable. Is the backend running?</div>;

  return (
    <MeContext.Provider value={me}>
      <div className="shell">
        <nav className="sidebar" aria-label="Main">
          <div className="brand">Teamwork Graph Lite</div>
          {NAV.map((n) => (
            <Link key={n.href} href={n.href} className={pathname === n.href ? "active" : ""}>
              {n.label}
            </Link>
          ))}
          <div className="sidebar-footer">
            <div className="muted small" title={me?.email}>
              {me?.display_name || me?.email}
            </div>
            <button className="link-button" onClick={logout}>
              Sign out
            </button>
          </div>
        </nav>
        <main className="content">{children}</main>
      </div>
    </MeContext.Provider>
  );
}
