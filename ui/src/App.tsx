import { useEffect, useMemo, useRef, useState } from "react";
import { DebugSidebar } from "./components/DebugSidebar";
import { FindingCard } from "./components/FindingCard";
import { PipelineStepper } from "./components/PipelineStepper";
import { ReportChat } from "./components/ReportChat";
import type {
  DemoDatasetOption,
  FilterClause,
  Finding,
  PipelineStepId,
  ReportDiff,
  ReportResponse,
  SessionResponse,
  TraceEvent,
} from "./types";

const API_BASE = "/api";

const DATASET_HINTS: Record<string, string> = {
  events_daily: "Chuỗi thời gian · có chu kỳ tuần, đổi trend, 2 spike, tụt nhóm android 5.2.0",
  users_wide: "Bảng rộng ~200 cột · cặp tương quan mạnh/âm, null cao, cột hằng & id",
  transactions: "Lệch phải (lognormal) · region north cao vượt trội, outlier & category hiếm",
  sessions_pq: "Parquet phân vùng theo giờ · có 1 partition thiếu data để kiểm tra độ tươi",
  noise_only: "Nhiễu ngẫu nhiên thuần · negative control đo finding giả",
};

function fmtMs(ms?: number | null): string {
  if (ms == null) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${Math.round(ms)}ms`;
}

export function App() {
  const [datasets, setDatasets] = useState<DemoDatasetOption[]>([]);
  const [selectedName, setSelectedName] = useState("events_daily");
  const [goal, setGoal] = useState("Tìm bất thường, xu hướng đổi chiều và khác biệt giữa các nhóm.");
  const [useLlm, setUseLlm] = useState(true);

  const [session, setSession] = useState<SessionResponse | null>(null);
  const [report, setReport] = useState<ReportResponse | null>(null);
  const [reportDiff, setReportDiff] = useState<ReportDiff | null>(null);
  const [showHidden, setShowHidden] = useState(false);
  const [focusFindingId, setFocusFindingId] = useState<string | null>(null);

  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [selectedStep, setSelectedStep] = useState<PipelineStepId | null>("profile");
  const [sideOpen, setSideOpen] = useState(true);
  const [sideTab, setSideTab] = useState<"chat" | "debug">("debug");

  const [loading, setLoading] = useState(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const runStartRef = useRef<number>(Date.now());

  useEffect(() => {
    fetch(`${API_BASE}/datasets`)
      .then((r) => r.json())
      .then((rows: DemoDatasetOption[]) => {
        setDatasets(rows);
        if (rows.length > 0) setSelectedName(rows[0].name);
      })
      .catch(() => setError("Không kết nối được API backend (localhost:8000)."));
  }, []);

  const createReportForSession = async (sess: SessionResponse) => {
    const resp = await fetch(`${API_BASE}/reports`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-User-Id": "user_alice" },
      body: JSON.stringify({ session_id: sess.session_id }),
    });
    if (!resp.ok) {
      const msg = await resp.text();
      setError(`Không tạo được Report từ session ${sess.session_id}: ${msg}`);
      return;
    }
    const rep: ReportResponse = await resp.json();
    setReport(rep);
    setReportDiff(null);
    // Default to whole-report chat so users can ask freely without having to pick a card first
    setFocusFindingId(null);
    setSideTab("chat");
    setSideOpen(true);
  };

  const handleAnalyze = async () => {
    const ds = datasets.find((d) => d.name === selectedName);
    if (!ds) return;
    setLoading(true);
    setError(null);
    setSession(null);
    setReport(null);
    setReportDiff(null);
    setFocusFindingId(null);
    setTrace([]);
    setSelectedStep("profile");
    setSideTab("debug");
    setSideOpen(true);
    runStartRef.current = Date.now();

    try {
      const resp = await fetch(`${API_BASE}/sessions/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-User-Id": "user_alice" },
        body: JSON.stringify({ dataset_ref: ds.dataset_ref, goal, use_llm: useLlm }),
      });
      if (!resp.ok || !resp.body) {
        throw new Error(await resp.text());
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const blocks = buffer.split("\n\n");
        buffer = blocks.pop() ?? "";

        for (const block of blocks) {
          let eventName = "message";
          let dataLine = "";
          for (const line of block.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
          }
          if (!dataLine) continue;
          const payload = JSON.parse(dataLine);

          if (eventName === "trace") {
            const ev = payload as TraceEvent;
            setTrace((prev) => [...prev, ev]);
            if (ev.status === "running" && ev.step !== "drill" && ev.step !== "conv_context" && ev.step !== "conv_intent" && ev.step !== "conv_validate") {
              setSelectedStep(ev.step);
            }
          } else if (eventName === "complete") {
            const sess = payload as SessionResponse;
            setSession(sess);
            if (sess.trace) setTrace(sess.trace);
            // Collapse stepper detail once finished so charts appear immediately above the fold
            setSelectedStep(null);
            await createReportForSession(sess);
          } else if (eventName === "error") {
            throw new Error(payload.detail ?? "Streaming analysis failed");
          }
        }
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  };

  const handleAskReport = async (question: string, overrideFocusId?: string | null) => {
    if (!report) return;
    const effectiveFocus = overrideFocusId !== undefined ? overrideFocusId : focusFindingId;
    setAsking(true);
    setError(null);
    setSideOpen(true);
    try {
      const resp = await fetch(`${API_BASE}/reports/${report.report_id}/turns/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-User-Id": "user_alice" },
        body: JSON.stringify({
          user_text: question,
          base_version: report.version,
          focus_finding_id: effectiveFocus,
          use_llm: useLlm,
        }),
      });
      if (!resp.ok || !resp.body) throw new Error(await resp.text());

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const blocks = buffer.split("\n\n");
        buffer = blocks.pop() ?? "";

        for (const block of blocks) {
          let eventName = "message";
          let dataLine = "";
          for (const line of block.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
          }
          if (!dataLine) continue;
          const payload = JSON.parse(dataLine);

          if (eventName === "trace") {
            setTrace((prev) => [...prev, payload as TraceEvent]);
          } else if (eventName === "complete") {
            const newRep: ReportResponse = payload.report;
            setReport(newRep);
            setReportDiff(null);
            const createdIds: string[] = payload.turn?.result?.finding_ids ?? [];
            const kind: string | undefined = payload.turn?.result?.kind;
            const labels: string[] = payload.turn?.result?.labels ?? [];
            if (
              createdIds.length > 0 &&
              (kind === "new_findings" || labels.includes("existing_finding"))
            ) {
              setFocusFindingId(createdIds[0]);
            }
          } else if (eventName === "error") {
            throw new Error(payload.detail ?? "Turn failed");
          }
        }
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setAsking(false);
    }
  };

  const handleConfirmTurn = async (turnId: string) => {
    if (!report) return;
    setAsking(true);
    setError(null);
    try {
      const resp = await fetch(`${API_BASE}/reports/${report.report_id}/turns/${turnId}/confirm`, {
        method: "POST",
        headers: { "X-User-Id": "user_alice" },
      });
      if (!resp.ok) throw new Error(await resp.text());
      const payload = await resp.json();
      setReport(payload.report as ReportResponse);
    } catch (err) {
      setError(String(err));
    } finally {
      setAsking(false);
    }
  };

  const handlePatchFinding = async (
    findingId: string,
    opts: { pin?: boolean; hide?: boolean; note?: string }
  ) => {
    if (!report) return;
    setError(null);
    const body: Record<string, unknown> = { base_version: report.version };
    if (opts.pin === true) body.pin_finding_id = findingId;
    if (opts.pin === false) body.unpin_finding_id = findingId;
    if (opts.hide === true) body.hide_finding_id = findingId;
    if (opts.hide === false) body.unhide_finding_id = findingId;
    if (opts.note) body.note = { finding_id: findingId, text: opts.note };

    try {
      const resp = await fetch(`${API_BASE}/reports/${report.report_id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", "X-User-Id": "user_alice" },
        body: JSON.stringify(body),
      });
      if (!resp.ok) throw new Error(await resp.text());
      setReport((await resp.json()) as ReportResponse);
      setReportDiff(null);
    } catch (err) {
      setError(String(err));
    }
  };

  const handleSelectVersion = async (ver: number) => {
    if (!report) return;
    try {
      const resp = await fetch(`${API_BASE}/reports/${report.report_id}?version=${ver}`);
      if (!resp.ok) throw new Error(await resp.text());
      setReport((await resp.json()) as ReportResponse);
      setReportDiff(null);
    } catch (err) {
      setError(String(err));
    }
  };

  const handleToggleDiff = async () => {
    if (!report) return;
    if (reportDiff) {
      setReportDiff(null);
      return;
    }
    const fromVer = report.version > 1 ? 1 : 1;
    const resp = await fetch(`${API_BASE}/reports/${report.report_id}/diff?from_version=${fromVer}&to_version=${report.version}`);
    if (resp.ok) setReportDiff((await resp.json()) as ReportDiff);
  };

  const handleDrill = async (opts: {
    finding_id: string;
    add_filters?: FilterClause[];
    split_by?: string;
    compare_dimension?: string;
  }) => {
    if (!session) return;
    setError(null);
    const t0 = Date.now();
    try {
      const resp = await fetch(`${API_BASE}/sessions/${session.session_id}/drill`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...opts, use_llm: useLlm }),
      });
      if (!resp.ok) throw new Error(await resp.text());
      const newFinding: Finding = await resp.json();
      setTrace((prev) => [
        ...prev,
        {
          ts_ms: Date.now() - runStartRef.current,
          step: "drill",
          status: "done",
          elapsed_ms: Date.now() - t0,
          finding_id: newFinding.finding_id,
          parent_finding_id: opts.finding_id,
          analysis_type: newFinding.analysis.type,
          params: newFinding.analysis.params,
          filters: newFinding.filters,
          engine: newFinding.provenance.engine,
          rows_scanned: newFinding.provenance.rows_scanned,
          sql_hash: newFinding.provenance.sql_hash,
          cache_hit: newFinding.provenance.cache_hit,
          signal_score: newFinding.signal_score,
          direction: newFinding.direction ?? undefined,
          final_status: newFinding.narrative_status,
          final_narrative: newFinding.narrative,
        },
      ]);
      setSession((prev) =>
        prev
          ? {
              ...prev,
              findings: [newFinding, ...prev.findings],
              drill_links: {
                ...(prev.drill_links ?? {}),
                [newFinding.finding_id]: opts.finding_id,
              },
            }
          : prev
      );
      setFocusFindingId(newFinding.finding_id);
    } catch (err) {
      setError(String(err));
    }
  };

  const dimensions = (session?.profile.columns ?? []).filter(
    (c) => c.role === "dimension" && !c.is_constant
  );

  const guardTraceByFinding = useMemo(() => {
    const map: Record<string, TraceEvent> = {};
    for (const ev of trace) {
      if (ev.step === "guard" && ev.status === "done" && ev.finding_id) {
        map[ev.finding_id] = ev;
      }
    }
    return map;
  }, [trace]);

  // Display report hydrated findings when a versioned report exists
  const displayEntries = report
    ? report.hydrated_findings.filter((e) => showHidden || !e.hidden)
    : (session?.findings ?? []).map((f, idx) => ({
        finding_id: f.finding_id,
        pinned: false,
        hidden: false,
        order: idx,
        origin_turn_id: null as string | null,
        finding: f,
        notes: [],
      }));

  const verifiedCount = displayEntries.filter((e) => e.finding.narrative_status === "verified").length;
  const fallbackCount = displayEntries.filter((e) => e.finding.narrative_status === "fallback_template").length;

  return (
    <div className={`app-shell ${sideOpen ? "debug-open" : ""}`}>
      <div className="page">
        <header className="header">
          <div>
            <h1>AutoEDA MVP — Interactive Report</h1>
            <p>Profile → Planner → Engine → Number Guard → Synthesize → Hỏi tiếp trên Report có version</p>
          </div>
        </header>

        <section className="controls">
          <select value={selectedName} onChange={(e) => setSelectedName(e.target.value)}>
            {datasets.map((d) => (
              <option key={d.name} value={d.name}>
                {d.label}
              </option>
            ))}
          </select>
          <input
            className="goal-input"
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            placeholder="Mục tiêu phân tích..."
          />
          <label className="toggle">
            <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
            Dùng LLM (dev server)
          </label>
          <button className="primary-btn" onClick={handleAnalyze} disabled={loading || datasets.length === 0}>
            {loading ? "Đang chạy pipeline..." : "Analyze (Live)"}
          </button>
        </section>

        {DATASET_HINTS[selectedName] && (
          <div className="dataset-hint">
            <strong>Đặc điểm dataset:</strong> {DATASET_HINTS[selectedName]}
          </div>
        )}

        {error && <div className="error-box">{error}</div>}

        {(loading || trace.length > 0 || session) && (
          <PipelineStepper
            trace={trace}
            session={session}
            isRunning={loading}
            selectedStep={selectedStep}
            onSelectStep={(s) => setSelectedStep((cur) => (cur === s ? null : s))}
          />
        )}

        {session && (
          <>
            <section className="kpi-row">
              <div className="kpi-card">
                <span className="kpi-label">Rows</span>
                <strong className="kpi-value">{session.profile.row_count.toLocaleString()}</strong>
                <span className="kpi-sub">{session.profile.columns.length} cột</span>
              </div>
              <div className="kpi-card">
                <span className="kpi-label">Plan Valid</span>
                <strong className="kpi-value">{(session.plan.valid_rate * 100).toFixed(0)}%</strong>
                <span className="kpi-sub">
                  {session.plan.accepted.length} ok · {session.plan.rejected.length} loại
                </span>
              </div>
              <div className="kpi-card">
                <span className="kpi-label">Findings</span>
                <strong className="kpi-value">{displayEntries.length}</strong>
                <span className="kpi-sub">
                  {report ? `${report.report_id} v${report.version}` : session.session_id}
                </span>
              </div>
              <div className="kpi-card">
                <span className="kpi-label">Number Guard</span>
                <strong className="kpi-value">
                  {verifiedCount} / {displayEntries.length}
                </strong>
                <span className="kpi-sub">verified ({fallbackCount} template)</span>
              </div>
              <div className="kpi-card">
                <span className="kpi-label">Total Time</span>
                <strong className="kpi-value">{fmtMs(session.total_elapsed_ms)}</strong>
                <span className="kpi-sub">0 số bịa lọt UI</span>
              </div>
            </section>

            {report ? (
              <section className="report-toolbar">
                <div className="report-toolbar-left">
                  <strong>Report {report.report_id}</strong>
                  <select
                    value={report.version}
                    onChange={(e) => handleSelectVersion(Number(e.target.value))}
                  >
                    {report.versions.map((v) => (
                      <option key={v.version} value={v.version}>
                        v{v.version} · {v.change_kind} ({v.finding_count} findings)
                      </option>
                    ))}
                  </select>
                  {report.versions.length > 1 && (
                    <button type="button" className="mini-btn" onClick={handleToggleDiff}>
                      {reportDiff ? "Đóng Diff" : "Xem Diff (vs v1)"}
                    </button>
                  )}
                  <button
                    type="button"
                    className="mini-btn primary"
                    onClick={() => {
                      setSideTab("chat");
                      setSideOpen(true);
                    }}
                  >
                    Hỏi tiếp (Chat)
                  </button>
                </div>
                <label className="toggle">
                  <input
                    type="checkbox"
                    checked={showHidden}
                    onChange={(e) => setShowHidden(e.target.checked)}
                  />
                  Hiện finding đã ẩn
                </label>
              </section>
            ) : (
              <section className="report-toolbar">
                <div className="report-toolbar-left">
                  <span>Phiên này chưa gắn Report có version.</span>
                  <button
                    type="button"
                    className="mini-btn primary"
                    onClick={() => createReportForSession(session)}
                  >
                    Tạo Report & Hỏi tiếp
                  </button>
                </div>
              </section>
            )}

            {reportDiff && (
              <section className="diff-box">
                <strong>Diff v{reportDiff.from_version} → v{reportDiff.to_version}:</strong>{" "}
                <span>+{reportDiff.added_finding_ids.length} finding mới</span> ·{" "}
                <span>{reportDiff.changed_findings.length} thay đổi trạng thái</span> ·{" "}
                <span>+{reportDiff.added_notes.length} ghi chú</span>
                {reportDiff.added_finding_ids.length > 0 && (
                  <div className="diff-list">
                    Thêm mới: <code>{reportDiff.added_finding_ids.join(", ")}</code>
                  </div>
                )}
              </section>
            )}

            <section className="summary-bar">
              <p>{report?.summary.text || session.summary}</p>
              {session.profile.missing_partitions && session.profile.missing_partitions.length > 0 && (
                <span className="warn-inline">
                  Cảnh báo độ tươi — thiếu partition: {session.profile.missing_partitions.join(", ")}
                </span>
              )}
            </section>

            <main className="grid">
              {displayEntries.map((entry) => (
                <FindingCard
                  key={entry.finding_id}
                  finding={entry.finding}
                  dimensions={dimensions}
                  parentFindingId={session.drill_links?.[entry.finding_id]}
                  originTurnId={entry.origin_turn_id}
                  pinned={entry.pinned}
                  hidden={entry.hidden}
                  notes={entry.notes}
                  isFocused={focusFindingId === entry.finding_id}
                  guardTrace={guardTraceByFinding[entry.finding_id]}
                  onFocus={() => {
                    setFocusFindingId(entry.finding_id);
                    setSideTab("chat");
                    setSideOpen(true);
                  }}
                  onPatch={report ? (opts) => handlePatchFinding(entry.finding_id, opts) : undefined}
                  onDrill={handleDrill}
                />
              ))}
            </main>
          </>
        )}
      </div>

      {!sideOpen ? (
        <button
          type="button"
          className={`dbg-edge-tab ${loading || asking ? "dbg-edge-running" : ""}`}
          onClick={() => setSideOpen(true)}
          title="Mở Chat & Debug"
        >
          <span className={`dbg-dot ${loading || asking ? "dbg-dot-live" : ""}`} />
          <span className="dbg-edge-label">Chat / Debug</span>
          <span className="dbg-edge-count">{trace.length}</span>
        </button>
      ) : (
        <aside className={`side-pane ${sideTab === "chat" ? "side-pane-light" : "side-pane-dark"}`}>
          <div className="side-tabs">
            <button
              type="button"
              className={`side-tab-btn ${sideTab === "chat" ? "active" : ""}`}
              onClick={() => setSideTab("chat")}
            >
              Hỏi đáp {report ? `(${report.turns.length})` : ""}
            </button>
            <button
              type="button"
              className={`side-tab-btn ${sideTab === "debug" ? "active" : ""}`}
              onClick={() => setSideTab("debug")}
            >
              Debug ({trace.length})
            </button>
            <button
              type="button"
              className="dbg-close-btn"
              onClick={() => setSideOpen(false)}
              title="Thu gọn panel"
            >
              ×
            </button>
          </div>

          <div className="side-pane-body">
            {sideTab === "chat" ? (
              <ReportChat
                report={report}
                focusFindingId={focusFindingId}
                asking={asking}
                onSelectFocus={(fid) => setFocusFindingId(fid)}
                onClearFocus={() => setFocusFindingId(null)}
                onAsk={handleAskReport}
                onConfirmTurn={handleConfirmTurn}
              />
            ) : (
              <DebugSidebar
                trace={trace}
                isRunning={loading || asking}
                isOpen={true}
                embedded={true}
                onToggle={() => setSideOpen(false)}
              />
            )}
          </div>
        </aside>
      )}
    </div>
  );
}
export default App;
