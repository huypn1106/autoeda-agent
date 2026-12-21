import { useEffect, useRef, useState } from "react";
import type { DebugStepId, TraceEvent } from "../types";

interface Props {
  trace: TraceEvent[];
  isRunning: boolean;
  isOpen: boolean;
  embedded?: boolean;
  onToggle: () => void;
}

const STEP_FILTERS: Array<{ id: "all" | DebugStepId; label: string }> = [
  { id: "all", label: "Tất cả" },
  { id: "profile", label: "Profile" },
  { id: "plan", label: "Plan" },
  { id: "engine", label: "Engine" },
  { id: "guard", label: "Guard" },
  { id: "synthesize", label: "Synth" },
  { id: "drill", label: "Drill" },
  { id: "conv_intent", label: "Intent" },
  { id: "conv_validate", label: "Slots" },
];

const STEP_BADGE_COLORS: Record<DebugStepId, string> = {
  profile: "dbg-step-profile",
  plan: "dbg-step-plan",
  engine: "dbg-step-engine",
  guard: "dbg-step-guard",
  synthesize: "dbg-step-synth",
  drill: "dbg-step-drill",
  conv_context: "dbg-step-profile",
  conv_intent: "dbg-step-plan",
  conv_validate: "dbg-step-guard",
};

function fmtMs(ms?: number | null): string {
  if (ms == null) return "";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${Math.round(ms)}ms`;
}

function summarizeEvent(ev: TraceEvent): string {
  if (ev.step === "profile") {
    if (ev.status === "running") return "Bắt đầu quét metadata & thống kê cột...";
    return `${(ev.row_count ?? 0).toLocaleString()} rows · ${ev.column_count ?? 0} cols · partitions=${ev.partitions_scanned?.length ?? 0}`;
  }
  if (ev.step === "plan") {
    if (ev.status === "running") return ev.use_llm ? "Gửi profile tới LLM (guided decoding)..." : "Chạy heuristic planner...";
    const src = ev.source ?? "unknown";
    const att = ev.debug?.attempts ?? 0;
    return `source=${src} · ok=${ev.accepted?.length ?? 0} rej=${ev.rejected?.length ?? 0}${att ? ` · attempts=${att}` : ""}`;
  }
  if (ev.step === "engine") {
    if (ev.status === "running") return `Chạy ${ev.analysis_type} (${ev.finding_id ?? ""})`;
    return `${ev.analysis_type} · ${ev.engine} · ${(ev.rows_scanned ?? 0).toLocaleString()} rows · score=${(ev.signal_score ?? 0).toFixed(2)}`;
  }
  if (ev.step === "guard") {
    if (ev.status === "running") return `Gọi LLM diễn giải ${ev.analysis_type}...`;
    return `${ev.analysis_type} · ${ev.mode} → ${ev.final_status}${(ev.attempts?.length ?? 0) > 1 ? " (retried)" : ""}`;
  }
  if (ev.step === "synthesize") {
    if (ev.status === "running") return `Khử trùng & xếp hạng ${ev.candidate_count ?? 0} candidates...`;
    return `top=${ev.total ?? 0} · verified=${ev.verified ?? 0} · fallback=${ev.fallback_template ?? 0}`;
  }
  if (ev.step === "drill") {
    return `${ev.analysis_type} · ${ev.engine} · ${ev.cache_hit ? "CACHE HIT" : "MISS"} · ${ev.final_status ?? ""}`;
  }
  if (ev.step === "conv_context") {
    return `focus=${ev.focus_finding_id ?? "NONE"} · recent_turns=${ev.recent_turns ?? 0}`;
  }
  if (ev.step === "conv_intent") {
    if (ev.status === "running") return `Phân loại: "${ev.user_text ?? ""}"`;
    return `intent=${String(ev.intent?.intent ?? "")} · source=${String(ev.debug?.source ?? "")}`;
  }
  if (ev.step === "conv_validate") {
    return `chip: ${ev.chip ?? ""}`;
  }
  return "";
}

function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      // Clipboard unavailable in restricted browser contexts
    }
  };
  return (
    <button type="button" className="dbg-copy-btn" onClick={handleCopy}>
      {copied ? "Copied!" : label}
    </button>
  );
}

function CodeBlock({ title, content, lang = "" }: { title: string; content: string; lang?: string }) {
  return (
    <div className="dbg-code-wrap">
      <div className="dbg-code-head">
        <span>{title}</span>
        <CopyButton text={content} />
      </div>
      <pre className={`dbg-code ${lang ? `dbg-lang-${lang}` : ""}`}>{content}</pre>
    </div>
  );
}

export function DebugSidebar({ trace, isRunning, isOpen, embedded, onToggle }: Props) {
  const [filter, setFilter] = useState<"all" | DebugStepId>("all");
  const [viewMode, setViewMode] = useState<"timeline" | "raw">("timeline");
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const filtered = filter === "all" ? trace : trace.filter((e) => e.step === filter);

  useEffect(() => {
    if (isOpen && isRunning && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [trace.length, isOpen, isRunning]);

  const counts = trace.reduce<Record<string, number>>((acc, e) => {
    acc[e.step] = (acc[e.step] ?? 0) + 1;
    return acc;
  }, {});

  const toggleIdx = (idx: number) => {
    setExpanded((prev) => ({ ...prev, [idx]: !prev[idx] }));
  };

  if (!isOpen) {
    return (
      <button
        type="button"
        className={`dbg-edge-tab ${isRunning ? "dbg-edge-running" : ""}`}
        onClick={onToggle}
        title="Mở tab Debug"
      >
        <span className={`dbg-dot ${isRunning ? "dbg-dot-live" : ""}`} />
        <span className="dbg-edge-label">Debug</span>
        <span className="dbg-edge-count">{trace.length}</span>
      </button>
    );
  }

  return (
    <aside className={embedded ? "dbg-panel dbg-embedded" : "dbg-panel"}>
      <div className="dbg-header">
        <div className="dbg-title">
          <span className={`dbg-dot ${isRunning ? "dbg-dot-live" : ""}`} />
          <strong>Debug Trace</strong>
          <span className="dbg-count-pill">{trace.length}</span>
        </div>
        <div className="dbg-header-actions">
          <div className="dbg-mode-switch">
            <button
              type="button"
              className={viewMode === "timeline" ? "active" : ""}
              onClick={() => setViewMode("timeline")}
            >
              Timeline
            </button>
            <button
              type="button"
              className={viewMode === "raw" ? "active" : ""}
              onClick={() => setViewMode("raw")}
            >
              JSON
            </button>
          </div>
          <CopyButton text={JSON.stringify(filtered, null, 2)} label="Copy All" />
          <button type="button" className="dbg-close-btn" onClick={onToggle} title="Thu gọn Debug">
            ×
          </button>
        </div>
      </div>

      <div className="dbg-filters">
        {STEP_FILTERS.map((f) => {
          const n = f.id === "all" ? trace.length : counts[f.id] ?? 0;
          return (
            <button
              key={f.id}
              type="button"
              className={`dbg-filter-pill ${filter === f.id ? "active" : ""}`}
              onClick={() => setFilter(f.id)}
            >
              {f.label} <span className="dbg-pill-n">{n}</span>
            </button>
          );
        })}
      </div>

      <div className="dbg-body" ref={scrollRef}>
        {filtered.length === 0 ? (
          <div className="dbg-empty">
            Chưa có event nào. Bấm <strong>Analyze (Live)</strong> để xem chi tiết SQL, prompt LLM, number guard và thời gian chạy từng bước.
          </div>
        ) : viewMode === "raw" ? (
          <CodeBlock title={`Trace JSON (${filtered.length} events)`} content={JSON.stringify(filtered, null, 2)} lang="json" />
        ) : (
          <div className="dbg-timeline">
            {filtered.map((ev, idx) => {
              const isExp = !!expanded[idx];
              const hasWarn =
                (ev.explain_warnings?.length ?? 0) > 0 ||
                Boolean(ev.error) ||
                ev.source === "llm_fallback" ||
                (ev.rejected?.length ?? 0) > 0;
              return (
                <div
                  key={`${ev.ts_ms}-${ev.step}-${ev.finding_id ?? idx}`}
                  className={`dbg-event ${ev.status === "running" ? "dbg-ev-running" : ""} ${hasWarn ? "dbg-ev-warn" : ""}`}
                >
                  <button type="button" className="dbg-ev-head" onClick={() => toggleIdx(idx)}>
                    <span className="dbg-ts">+{fmtMs(ev.ts_ms)}</span>
                    <span className={`dbg-step-badge ${STEP_BADGE_COLORS[ev.step]}`}>{ev.step}</span>
                    <span className={`dbg-status ${ev.status === "running" ? "run" : "done"}`}>
                      {ev.status}
                    </span>
                    {ev.elapsed_ms != null && <span className="dbg-dur">{fmtMs(ev.elapsed_ms)}</span>}
                    <span className="dbg-chevron">{isExp ? "▾" : "▸"}</span>
                  </button>
                  <div className="dbg-ev-summary">{summarizeEvent(ev)}</div>

                  {isExp && (
                    <div className="dbg-ev-details">
                      {ev.error && (
                        <div className="dbg-warn-box">
                          <strong>Error:</strong> {ev.error}
                        </div>
                      )}

                      {ev.explain_warnings && ev.explain_warnings.length > 0 && (
                        <div className="dbg-warn-box">
                          <strong>EXPLAIN warnings:</strong> {ev.explain_warnings.join(" | ")}
                        </div>
                      )}

                      {ev.sql && <CodeBlock title={`SQL (${ev.engine ?? "engine"} · hash=${ev.sql_hash ?? ""})`} content={ev.sql} lang="sql" />}

                      {ev.step === "engine" && ev.sample_ratio != null && (
                        <div className="dbg-kv-row">
                          <span>sample_ratio: <strong>{(ev.sample_ratio * 100).toFixed(0)}%</strong></span>
                          <span>rows_scanned: <strong>{(ev.rows_scanned ?? 0).toLocaleString()}</strong></span>
                          <span>direction: <strong>{ev.direction ?? "—"}</strong></span>
                        </div>
                      )}

                      {ev.numbers_preview && (
                        <CodeBlock
                          title="Computed numbers (engine)"
                          content={JSON.stringify(ev.numbers_preview, null, 2)}
                          lang="json"
                        />
                      )}

                      {ev.debug?.system_prompt && (
                        <CodeBlock title="Planner System Prompt" content={ev.debug.system_prompt} />
                      )}
                      {ev.debug?.user_prompt && (
                        <CodeBlock title="Planner User Prompt" content={ev.debug.user_prompt} />
                      )}
                      {ev.debug?.profile_summary && !ev.debug?.user_prompt && (
                        <CodeBlock title="Profile Summary" content={ev.debug.profile_summary} />
                      )}
                      {ev.debug?.raw_output != null && (
                        <CodeBlock
                          title={`Planner Raw Output (attempts=${ev.debug.attempts ?? 1})`}
                          content={JSON.stringify(ev.debug.raw_output, null, 2)}
                          lang="json"
                        />
                      )}

                      {ev.prompt && (
                        <>
                          <CodeBlock title="Worker Narrative Prompt (User)" content={ev.prompt.user} />
                        </>
                      )}

                      {ev.attempts && ev.attempts.length > 0 && (
                        <div className="dbg-attempts">
                          {ev.attempts.map((a, ai) => (
                            <div key={ai} className={`dbg-attempt ${a.ok ? "ok" : "fail"}`}>
                              <div className="dbg-attempt-head">
                                <span>{a.stage}</span>
                                <strong>{a.ok ? "PASS" : "BLOCKED"}</strong>
                              </div>
                              <div className="dbg-attempt-text">{a.draft}</div>
                              <div className="chip-row">
                                {a.matched.map((m, mi) => (
                                  <span key={`m-${mi}`} className="chip chip-ok">✓ {m}</span>
                                ))}
                                {a.unmatched.map((u, ui) => (
                                  <span key={`u-${ui}`} className="chip chip-err">✕ {u}</span>
                                ))}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}

                      <CodeBlock
                        title="Raw Event Payload"
                        content={JSON.stringify(ev, null, 2)}
                        lang="json"
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </aside>
  );
}
