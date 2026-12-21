import Highcharts from "highcharts";
import HighchartsReact from "highcharts-react-official";
import type {
  ColumnProfile,
  PipelineStepId,
  RankingItem,
  SessionResponse,
  TraceEvent,
} from "../types";

interface Props {
  trace: TraceEvent[];
  session: SessionResponse | null;
  isRunning: boolean;
  selectedStep: PipelineStepId | null;
  onSelectStep: (step: PipelineStepId) => void;
}

const STEPS: Array<{ id: PipelineStepId; num: string; title: string; subtitle: string }> = [
  { id: "profile", num: "1", title: "Profile", subtitle: "Quét schema, role, null & partition" },
  { id: "plan", num: "2", title: "Planner", subtitle: "LLM chọn enum + kiểm tra code" },
  { id: "engine", num: "3", title: "Engine", subtitle: "SQL deterministic & tính số" },
  { id: "guard", num: "4", title: "Number Guard", subtitle: "Diễn giải & chặn số bịa" },
  { id: "synthesize", num: "5", title: "Synthesize", subtitle: "Khử trùng & xếp hạng tín hiệu" },
];

const ROLE_COLORS: Record<string, string> = {
  measure: "#2563eb",
  dimension: "#0d9488",
  time: "#d97706",
  id: "#64748b",
};

function fmtMs(ms?: number | null): string {
  if (ms == null) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${Math.round(ms)}ms`;
}

function summarizeStep(step: PipelineStepId, events: TraceEvent[]) {
  const stepEvents = events.filter((e) => e.step === step);
  const doneEvents = stepEvents.filter((e) => e.status === "done");
  const runningEvents = stepEvents.filter((e) => e.status === "running");

  let status: "pending" | "running" | "done" | "warn" = "pending";
  if (runningEvents.length > doneEvents.length) status = "running";
  else if (doneEvents.length > 0) status = "done";

  let metric = "Chờ chạy";
  let elapsed = "";

  if (step === "profile") {
    const d = doneEvents[doneEvents.length - 1];
    if (d) {
      metric = `${(d.row_count ?? 0).toLocaleString()} dòng · ${d.column_count ?? 0} cột`;
      elapsed = fmtMs(d.elapsed_ms);
      if ((d.missing_partitions?.length ?? 0) > 0) status = "warn";
    } else if (status === "running") {
      metric = "Đang quét bảng...";
    }
  } else if (step === "plan") {
    const d = doneEvents[doneEvents.length - 1];
    if (d) {
      const ok = d.accepted?.length ?? 0;
      const rej = d.rejected?.length ?? 0;
      metric = `${ok} chấp nhận${rej > 0 ? ` · ${rej} loại` : ""}`;
      elapsed = fmtMs(d.elapsed_ms);
      if (d.source === "llm_fallback" || rej > 0) status = "warn";
    } else if (status === "running") {
      metric = "Đang lập kế hoạch...";
    }
  } else if (step === "engine") {
    if (doneEvents.length > 0 || runningEvents.length > 0) {
      const totalMs = doneEvents.reduce((acc, e) => acc + (e.elapsed_ms ?? 0), 0);
      metric = `${doneEvents.length}/${runningEvents.length} tác vụ`;
      elapsed = totalMs > 0 ? fmtMs(totalMs) : "";
    }
  } else if (step === "guard") {
    if (doneEvents.length > 0 || runningEvents.length > 0) {
      const verified = doneEvents.filter((e) => e.final_status === "verified").length;
      const fallback = doneEvents.filter((e) => e.final_status === "fallback_template").length;
      metric = `${verified} verified · ${fallback} template`;
      if (fallback > 0 && verified === 0) status = "warn";
    }
  } else if (step === "synthesize") {
    const d = doneEvents[doneEvents.length - 1];
    if (d) {
      metric = `Top ${d.total ?? 0} phát hiện`;
      elapsed = fmtMs(d.elapsed_ms);
    } else if (status === "running") {
      metric = "Đang xếp hạng...";
    }
  }

  return { status, metric, elapsed, doneEvents, runningEvents };
}

function RankingChart({ ranking }: { ranking: RankingItem[] }) {
  if (ranking.length === 0) return <p className="empty-hint">Chưa có dữ liệu xếp hạng.</p>;
  const options: Highcharts.Options = {
    chart: { type: "bar", height: Math.max(180, ranking.length * 34), backgroundColor: "transparent" },
    title: { text: undefined },
    credits: { enabled: false },
    legend: { enabled: false },
    xAxis: {
      categories: ranking.map((r) => `${r.analysis_type} · ${r.title.slice(0, 34)}`),
      labels: { style: { fontSize: "12px", color: "#334155" } },
    },
    yAxis: {
      min: 0,
      max: Math.max(1, ...ranking.map((r) => r.signal_score)),
      title: { text: "signal_score", style: { fontSize: "11px" } },
    },
    tooltip: {
      pointFormat: "<b>{point.y:.2f}</b>",
    },
    series: [
      {
        type: "bar",
        name: "Signal Score",
        data: ranking.map((r) => ({
          y: Number(r.signal_score.toFixed(3)),
          color: r.signal_score >= 0.8 ? "#dc2626" : r.signal_score >= 0.4 ? "#2563eb" : "#64748b",
        })),
        dataLabels: { enabled: true, format: "{point.y:.2f}", style: { fontSize: "11px" } },
      },
    ],
  };
  return <HighchartsReact highcharts={Highcharts} options={options} />;
}

export function PipelineStepper({ trace, session, isRunning, selectedStep, onSelectStep }: Props) {
  const summaries = Object.fromEntries(STEPS.map((s) => [s.id, summarizeStep(s.id, trace)])) as Record<
    PipelineStepId,
    ReturnType<typeof summarizeStep>
  >;

  const profileDone = summaries.profile.doneEvents[summaries.profile.doneEvents.length - 1];
  const planDone = summaries.plan.doneEvents[summaries.plan.doneEvents.length - 1];
  const synthDone = summaries.synthesize.doneEvents[summaries.synthesize.doneEvents.length - 1];
  const columns: ColumnProfile[] = session?.profile.columns ?? [];

  return (
    <section className="pipeline-panel">
      <div className="pipeline-header">
        <div>
          <strong>Luồng xử lý AutoEDA (Step-by-Step)</strong>
          <span className="pipeline-sub">
            {isRunning
              ? "Đang chạy trực tiếp từng bước..."
              : "Click vào từng bước để xem chi tiết bên trong"}
          </span>
        </div>
        {session?.total_elapsed_ms != null && (
          <span className="badge badge-neutral">Tổng: {fmtMs(session.total_elapsed_ms)}</span>
        )}
      </div>

      <div className="stepper-track">
        {STEPS.map((step, idx) => {
          const info = summaries[step.id];
          const isSelected = selectedStep === step.id;
          return (
            <div key={step.id} className="stepper-slot">
              <button
                type="button"
                className={`step-node step-${info.status} ${isSelected ? "step-selected" : ""}`}
                onClick={() => onSelectStep(step.id)}
              >
                <div className="step-node-top">
                  <span className="step-num">
                    {info.status === "done" ? "✓" : info.status === "warn" ? "!" : step.num}
                  </span>
                  <span className="step-title">{step.title}</span>
                  {info.elapsed && <span className="step-time">{info.elapsed}</span>}
                </div>
                <div className="step-metric">{info.metric}</div>
                <div className="step-desc">{step.subtitle}</div>
              </button>
              {idx < STEPS.length - 1 && <span className="step-arrow">→</span>}
            </div>
          );
        })}
      </div>

      {selectedStep === "profile" && profileDone && (
        <div className="step-detail">
          <div className="detail-title-row">
            <h4>Chi tiết Bước 1 — Profile dữ liệu</h4>
            <div className="badges">
              <span className="badge badge-neutral">
                Partitions: {profileDone.partitions_scanned?.length ?? 0}
              </span>
              {(profileDone.missing_partitions?.length ?? 0) > 0 && (
                <span className="badge badge-warn">
                  Thiếu partition: {profileDone.missing_partitions?.join(", ")}
                </span>
              )}
            </div>
          </div>

          {profileDone.role_counts && (
            <div className="role-bar-wrap">
              <div className="role-bar">
                {Object.entries(profileDone.role_counts).map(([role, count]) => {
                  const total = profileDone.column_count || 1;
                  const pct = (count / total) * 100;
                  return (
                    <div
                      key={role}
                      className="role-segment"
                      style={{ width: `${pct}%`, background: ROLE_COLORS[role] ?? "#94a3b8" }}
                      title={`${role}: ${count} cột (${pct.toFixed(1)}%)`}
                    />
                  );
                })}
              </div>
              <div className="role-legend">
                {Object.entries(profileDone.role_counts).map(([role, count]) => (
                  <span key={role} className="role-legend-item">
                    <span className="dot" style={{ background: ROLE_COLORS[role] ?? "#94a3b8" }} />
                    {role}: <strong>{count}</strong>
                  </span>
                ))}
              </div>
            </div>
          )}

          {columns.length > 0 && (
            <div className="table-scroll">
              <table className="detail-table">
                <thead>
                  <tr>
                    <th>Cột</th>
                    <th>Kiểu</th>
                    <th>Role</th>
                    <th>Null %</th>
                    <th>Distinct</th>
                    <th>Ghi chú</th>
                  </tr>
                </thead>
                <tbody>
                  {columns.slice(0, 25).map((c) => (
                    <tr key={c.name}>
                      <td className="mono">{c.name}</td>
                      <td>{c.dtype}</td>
                      <td>
                        <span
                          className="role-pill"
                          style={{ background: ROLE_COLORS[c.role] ?? "#64748b" }}
                        >
                          {c.role}
                        </span>
                      </td>
                      <td>{(c.null_rate * 100).toFixed(1)}%</td>
                      <td>
                        {c.distinct_count.value != null
                          ? Math.round(c.distinct_count.value).toLocaleString()
                          : "—"}
                        {c.distinct_count.approx ? " (~)" : ""}
                      </td>
                      <td>{c.is_constant ? "Hằng số" : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {columns.length > 25 && (
                <p className="table-note">Hiển thị 25/{columns.length} cột đầu tiên.</p>
              )}
            </div>
          )}
        </div>
      )}

      {selectedStep === "plan" && planDone && (
        <div className="step-detail">
          <div className="detail-title-row">
            <h4>Chi tiết Bước 2 — Planner (Guided Decoding + Validator)</h4>
            <div className="badges">
              <span
                className={`badge ${
                  planDone.source === "llm"
                    ? "badge-ok"
                    : planDone.source === "llm_fallback"
                    ? "badge-warn"
                    : "badge-neutral"
                }`}
              >
                Nguồn:{" "}
                {planDone.source === "llm"
                  ? "LLM Server"
                  : planDone.source === "llm_fallback"
                  ? "Heuristic (LLM lỗi)"
                  : "Heuristic (--no-llm)"}
              </span>
              <span className="badge badge-neutral">
                Valid rate: {((planDone.valid_rate ?? 0) * 100).toFixed(0)}%
              </span>
            </div>
          </div>

          {planDone.error && (
            <div className="inline-alert">LLM không phản hồi đúng, đã fallback: {planDone.error}</div>
          )}

          <div className="plan-grid">
            {(planDone.accepted ?? []).map((item, i) => (
              <div key={i} className="plan-item plan-ok">
                <div className="plan-item-head">
                  <span className="tag tag-type">{item.type}</span>
                  <span className="badge badge-ok">ACCEPTED</span>
                </div>
                <div className="mono plan-params">{JSON.stringify(item.params)}</div>
                {item.reason && <p className="plan-reason">{item.reason}</p>}
              </div>
            ))}
            {(planDone.rejected ?? []).map((r, i) => (
              <div key={`rej-${i}`} className="plan-item plan-rej">
                <div className="plan-item-head">
                  <span className="tag tag-filter">{String(r.item?.type ?? "unknown")}</span>
                  <span className="badge badge-err">REJECTED</span>
                </div>
                <div className="mono plan-params">{JSON.stringify(r.item?.params ?? {})}</div>
                <p className="plan-reason err-text">Lý do loại: {r.error}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {selectedStep === "engine" && summaries.engine.doneEvents.length > 0 && (
        <div className="step-detail">
          <div className="detail-title-row">
            <h4>Chi tiết Bước 3 — Engine thực thi (Deterministic SQL + Stats)</h4>
          </div>
          <div className="table-scroll">
            <table className="detail-table">
              <thead>
                <tr>
                  <th>Phân tích</th>
                  <th>Tham số</th>
                  <th>Engine</th>
                  <th>Rows scanned</th>
                  <th>Signal</th>
                  <th>Direction</th>
                  <th>Thời gian</th>
                  <th>SQL hash</th>
                </tr>
              </thead>
              <tbody>
                {summaries.engine.doneEvents.map((e, i) => (
                  <tr key={e.finding_id ?? i}>
                    <td>
                      <span className="tag tag-type">{e.analysis_type}</span>
                    </td>
                    <td className="mono small-cell">{JSON.stringify(e.params)}</td>
                    <td>
                      <span className="badge badge-neutral">{e.engine}</span>
                    </td>
                    <td>{(e.rows_scanned ?? 0).toLocaleString()}</td>
                    <td>
                      <div className="mini-score">
                        <div
                          className="mini-score-fill"
                          style={{ width: `${Math.min(100, (e.signal_score ?? 0) * 100)}%` }}
                        />
                      </div>
                      <span className="mono">{(e.signal_score ?? 0).toFixed(2)}</span>
                    </td>
                    <td>{e.direction ?? "—"}</td>
                    <td>{fmtMs(e.elapsed_ms)}</td>
                    <td className="mono small-cell">{e.sql_hash}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {selectedStep === "guard" && summaries.guard.doneEvents.length > 0 && (
        <div className="step-detail">
          <div className="detail-title-row">
            <h4>Chi tiết Bước 4 — Audit Number Guard (Chặn số bịa)</h4>
          </div>
          <div className="guard-list">
            {summaries.guard.doneEvents.map((e, i) => (
              <div key={e.finding_id ?? i} className="guard-item">
                <div className="guard-head">
                  <div>
                    <span className="tag tag-type">{e.analysis_type}</span>
                    <span className="mono small-cell">{e.finding_id}</span>
                  </div>
                  <div className="badges">
                    <span className="badge badge-neutral">
                      {e.mode === "llm" ? "LLM + Guard" : "Template trực tiếp"}
                    </span>
                    <span
                      className={`badge ${
                        e.final_status === "verified" ? "badge-ok" : "badge-warn"
                      }`}
                    >
                      {e.final_status}
                    </span>
                  </div>
                </div>

                {e.error && <div className="inline-alert">LLM lỗi: {e.error}</div>}

                {(e.attempts ?? []).length > 0 ? (
                  <div className="attempts-list">
                    {(e.attempts ?? []).map((a, idx) => (
                      <div key={idx} className={`attempt-box ${a.ok ? "attempt-ok" : "attempt-fail"}`}>
                        <div className="attempt-head">
                          <strong>{a.stage === "draft_1" ? "Bản nháp 1" : "Retry 1"}</strong>
                          <span className={`badge ${a.ok ? "badge-ok" : "badge-err"}`}>
                            {a.ok ? "PASS" : "BLOCKED"}
                          </span>
                        </div>
                        <p className="attempt-text">{a.draft}</p>
                        <div className="chip-row">
                          {a.matched.map((num, ni) => (
                            <span key={`m-${ni}`} className="chip chip-ok">
                              ✓ {num}
                            </span>
                          ))}
                          {a.unmatched.map((num, ni) => (
                            <span key={`u-${ni}`} className="chip chip-err">
                              ✕ {num}
                            </span>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="attempt-text muted">{e.final_narrative}</p>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {selectedStep === "synthesize" && synthDone && (
        <div className="step-detail">
          <div className="detail-title-row">
            <h4>Chi tiết Bước 5 — Synthesizer (Xếp hạng theo signal_score)</h4>
            <div className="badges">
              <span className="badge badge-ok">verified: {synthDone.verified ?? 0}</span>
              <span className="badge badge-warn">
                fallback_template: {synthDone.fallback_template ?? 0}
              </span>
            </div>
          </div>
          <RankingChart ranking={synthDone.ranking ?? []} />
        </div>
      )}
    </section>
  );
}
