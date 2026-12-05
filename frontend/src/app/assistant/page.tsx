"use client";

import Link from "next/link";
import { type FormEvent, useEffect, useRef, useState } from "react";

import AppShell from "@/components/AppShell";
import { AnswerText, Card, CitationCard, ErrorBox, TraceLink } from "@/components/ui";
import { api } from "@/lib/api";
import type { ChatResponse } from "@/lib/types";

type Turn = { question: string; response?: ChatResponse; error?: string };

const EXAMPLES = [
  "What is blocking the payment gateway integration in Project Apollo?",
  "What did the team decide in the Apollo weekly sync?",
  "Why did we choose PayBridge?",
  "Which work is assigned to David Kim?",
];

function Assistant() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => bottom.current?.scrollIntoView({ behavior: "smooth" }), [turns]);

  async function ask(e?: FormEvent, preset?: string) {
    e?.preventDefault();
    const q = (preset ?? question).trim();
    if (!q || busy) return;
    setQuestion("");
    setBusy(true);
    setTurns((t) => [...t, { question: q }]);
    try {
      const r = await api<ChatResponse>("/api/chat", { json: { question: q, conversation_id: conversationId } });
      setConversationId(r.conversation_id);
      setTurns((t) => t.map((turn, i) => (i === t.length - 1 ? { ...turn, response: r } : turn)));
    } catch (err) {
      setTurns((t) => t.map((turn, i) => (i === t.length - 1 ? { ...turn, error: (err as Error).message } : turn)));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="row">
        <h1 className="grow">AI assistant</h1>
        <button onClick={() => { setTurns([]); setConversationId(null); }} disabled={busy}>New conversation</button>
      </div>
      <p className="muted small">
        Answers use only your connected sources and cite every claim. Click a citation to open the evidence.
      </p>
      {!turns.length && (
        <Card title="Try asking">
          <div className="stack">
            {EXAMPLES.map((ex) => (
              <button key={ex} onClick={() => ask(undefined, ex)} style={{ textAlign: "left" }}>{ex}</button>
            ))}
          </div>
        </Card>
      )}
      <div className="chat">
        {turns.map((t, i) => (
          <div key={i} className="stack">
            <div className="msg-user">{t.question}</div>
            {t.error && <ErrorBox error={t.error} />}
            {!t.response && !t.error && <div className="msg-assistant muted">Searching your sources…</div>}
            {t.response && (
              <div className="msg-assistant">
                {t.response.insufficient_evidence && <div className="alert alert-info">Insufficient evidence</div>}
                <AnswerText answer={t.response.answer} citations={t.response.citations} />
                {!!t.response.citations.length && (
                  <div className="citations">
                    {t.response.citations.map((c) => <CitationCard key={c.id} c={c} />)}
                  </div>
                )}
                {!!t.response.related_entities.length && (
                  <p className="small muted">
                    Related:{" "}
                    {t.response.related_entities.slice(0, 8).map((r, j) => (
                      <span key={r.id}>
                        {j > 0 && " · "}
                        <Link href={`/entities/${r.id}`}>{r.title}</Link>
                      </span>
                    ))}
                  </p>
                )}
                <div className="row small muted">
                  <span>{t.response.provider} · {t.response.model}</span>
                  <TraceLink traceId={t.response.trace_id} label="Show reasoning steps" />
                </div>
              </div>
            )}
          </div>
        ))}
        <div ref={bottom} />
      </div>
      <form className="row" onSubmit={ask} style={{ marginTop: "1rem" }}>
        <input className="grow" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={2000}
          placeholder="Ask about your projects, tasks, documents and people…" aria-label="Question" />
        <button className="primary" disabled={busy || !question.trim()}>{busy ? "Thinking…" : "Ask"}</button>
      </form>
    </>
  );
}

export default function Page() {
  return (
    <AppShell>
      <Assistant />
    </AppShell>
  );
}
