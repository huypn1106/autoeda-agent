import { useState } from "react";
import Highcharts from "highcharts";
import HighchartsReact from "highcharts-react-official";
import { toHighchartsOptions } from "../charts/toHighcharts";
import type { ColumnProfile, FilterClause, Finding, ReportNote, TraceEvent } from "../types";

interface Props {
  finding: Finding;
  dimensions: ColumnProfile[];
  parentFindingId?: string;
  originTurnId?: string | null;
  pinned?: boolean;
  hidden?: boolean;
  notes?: ReportNote[];
  isFocused?: boolean;
  guardTrace?: TraceEvent;
  onFocus?: () => void;
  onPatch?: (opts: { pin?: boolean; hide?: boolean; note?: string }) => Promise<void>;
  onDrill: (opts: {
    finding_id: string;
    add_filters?: FilterClause[];
    split_by?: string;
    compare_dimension?: string;
  }) => Promise<void>;
}

const VALID_STATUSES = new Set(["verified", "fallback_template"]);

const TYPE_LABELS: Record<string, string> = {
  distribution: "Phân phối",
  correlation: "Tương quan",
  segment_compare: "So sánh nhóm",
  anomaly: "Bất thường",
  trend: "Xu hướng",
  contribution: "Phân rã đóng góp",
};

export function FindingCard({
  finding,
  dimensions,
  parentFindingId,
  originTurnId,
  pinned,
  hidden,
  notes,
  isFocused,
  guardTrace,
  onFocus,
  onPatch,
  onDrill,
}: Props) {
  const [filterCol, setFilterCol] = useState(dimensions[0]?.name ?? "");
  const [filterVal, setFilterVal] = useState("");
  const [targetDim, setTargetDim] = useState(dimensions[0]?.name ?? "");
  const [busy, setBusy] = useState(false);
  const [showAudit, setShowAudit] = useState(false);
  const [showDrill, setShowDrill] = useState(false);
  const [noteInput, setNoteInput] = useState("");
  const [showNoteBox, setShowNoteBox] = useState(false);

  // Defensive UI gate: never show raw narrative if status is missing or unverified
  const isSafeNarrative = VALID_STATUSES.has(finding.narrative_status);
  const numberEntries = Object.entries(finding.numbers);
  const sampleRatios = numberEntries.map(([, n]) => n.sample_ratio);
  const minSample = sampleRatios.length ? Math.min(...sampleRatios) : 1;
  const approxErrors = numberEntries
    .filter(([, n]) => n.approx && n.error != null && n.error > 0)
    .slice(0, 2);

  const runDrill = async (opts: Parameters<Props["onDrill"]>[0]) => {
    setBusy(true);
    try {
      await onDrill(opts);
    } finally {
      setBusy(false);
    }
  };

  return (
    <article
      className={`card ${parentFindingId ? "card-drilled" : ""} ${isFocused ? "card-focused" : ""} ${hidden ? "card-hidden" : ""}`}
    >
      <div className="card-header">
        <div className="card-tags">
          <span className="tag tag-type">
            {TYPE_LABELS[finding.analysis.type] ?? finding.analysis.type}
          </span>
          {pinned && <span className="tag tag-pin">Đã ghim</span>}
          {hidden && <span className="tag tag-filter">Đã ẩn</span>}
          {isFocused && <span className="tag tag-focus">Đang hỏi</span>}
          {parentFindingId && <span className="tag tag-drill">Đào sâu</span>}
          {finding.filters.length > 0 && (
            <span className="tag tag-filter">
              {finding.filters.map((f) => `${f.col}${f.op}${String(f.value)}`).join(", ")}
            </span>
          )}
        </div>
        <div className="badges">
          <span
            className={`badge ${
              finding.narrative_status === "verified" ? "badge-ok" : "badge-neutral"
            }`}
            title={`narrative_status=${finding.narrative_status}`}
          >
            {finding.narrative_status === "verified" ? "Đã kiểm số" : "Template"}
          </span>
          {minSample < 1 && (
            <span className="badge badge-warn">Sample {(minSample * 100).toFixed(0)}%</span>
          )}
          {finding.provenance.cache_hit && <span className="badge badge-cache">Cache</span>}
        </div>
      </div>

      <HighchartsReact highcharts={Highcharts} options={toHighchartsOptions(finding.chart)} />

      <p className="narrative">
        {isSafeNarrative ? finding.narrative : "[Blocked: narrative did not pass number guard]"}
      </p>

      {notes && notes.length > 0 && (
        <div className="card-notes">
          {notes.map((n, i) => (
            <div key={i} className="card-note-item">
              <strong>Ghi chú:</strong> {n.text}
            </div>
          ))}
        </div>
      )}

      <div className="card-action-bar">
        {onFocus && (
          <button
            type="button"
            className={`mini-btn ${isFocused ? "primary" : "ask-btn"}`}
            onClick={onFocus}
          >
            {isFocused ? "Đang hỏi card này" : "Hỏi về card này"}
          </button>
        )}
        {dimensions.length > 0 && (
          <button
            type="button"
            className={`mini-btn ${showDrill ? "active-btn" : ""}`}
            onClick={() => setShowDrill((v) => !v)}
          >
            Đào sâu {showDrill ? "▴" : "▾"}
          </button>
        )}
        {onPatch && (
          <>
            <button type="button" className="mini-btn" onClick={() => onPatch({ pin: !pinned })}>
              {pinned ? "Bỏ ghim" : "Ghim"}
            </button>
            <button type="button" className="mini-btn" onClick={() => onPatch({ hide: !hidden })}>
              {hidden ? "Hiện" : "Ẩn"}
            </button>
            <button type="button" className="mini-btn" onClick={() => setShowNoteBox((v) => !v)}>
              Ghi chú
            </button>
          </>
        )}
        <button
          type="button"
          className="link-btn"
          onClick={() => setShowAudit((v) => !v)}
        >
          {showAudit ? "Ẩn chi tiết" : "Chi tiết & SQL"}
        </button>
      </div>

      {showNoteBox && onPatch && (
        <div className="note-inline-form">
          <input
            value={noteInput}
            onChange={(e) => setNoteInput(e.target.value)}
            placeholder="Nhập ghi chú cho biểu đồ này..."
          />
          <button
            type="button"
            className="mini-btn primary"
            disabled={!noteInput.trim()}
            onClick={async () => {
              await onPatch({ note: noteInput.trim() });
              setNoteInput("");
              setShowNoteBox(false);
            }}
          >
            Lưu
          </button>
        </div>
      )}

      {showDrill && dimensions.length > 0 && (
        <div className="drill-bar">
          <select value={filterCol} onChange={(e) => setFilterCol(e.target.value)}>
            {dimensions.map((d) => (
              <option key={d.name} value={d.name}>
                {d.name}
              </option>
            ))}
          </select>
          <input
            placeholder="giá trị lọc (vd: android)"
            value={filterVal}
            onChange={(e) => setFilterVal(e.target.value)}
          />
          <button
            disabled={busy || !filterCol || !filterVal.trim()}
            onClick={() =>
              runDrill({
                finding_id: finding.finding_id,
                add_filters: [{ col: filterCol, op: "=", value: filterVal.trim() }],
              })
            }
          >
            Lọc
          </button>

          <select value={targetDim} onChange={(e) => setTargetDim(e.target.value)}>
            {dimensions.map((d) => (
              <option key={d.name} value={d.name}>
                {d.name}
              </option>
            ))}
          </select>
          {finding.analysis.type === "anomaly" && (
            <button
              disabled={busy || !targetDim}
              onClick={() => runDrill({ finding_id: finding.finding_id, split_by: targetDim })}
            >
              Tách cột
            </button>
          )}
          <button
            disabled={busy || !targetDim}
            onClick={() => runDrill({ finding_id: finding.finding_id, compare_dimension: targetDim })}
          >
            So sánh
          </button>
        </div>
      )}

      {showAudit && (
        <div className="audit-drawer">
          <div className="audit-section">
            <strong>Nguồn gốc & Thực thi</strong>
            <div className="meta-row">
              <span>ID: <code>{finding.finding_id}</code></span>
              <span>Signal: {finding.signal_score.toFixed(2)}</span>
              <span>Engine: {finding.provenance.engine}</span>
              <span>Rows: {finding.provenance.rows_scanned.toLocaleString()}</span>
              {finding.provenance.elapsed_ms != null && (
                <span>{Math.round(finding.provenance.elapsed_ms)}ms</span>
              )}
              <span>
                Sampling: {minSample < 1 ? `${(minSample * 100).toFixed(0)}%` : "100%"} (
                {finding.provenance.sample_method ?? "none"})
              </span>
              {finding.provenance.model && <span>Model: {finding.provenance.model}</span>}
              {originTurnId && <span>Turn: {originTurnId}</span>}
              {parentFindingId && <span>Parent: {parentFindingId}</span>}
            </div>
            {approxErrors.length > 0 && (
              <div className="meta-row" style={{ marginTop: 4 }}>
                <span>
                  Sai số xấp xỉ:{" "}
                  {approxErrors.map(([k, n]) => `${k} ±${n.error?.toFixed(2)}`).join(" · ")}
                </span>
              </div>
            )}
            {finding.provenance.sql ? (
              <pre className="mono sql-pre">{finding.provenance.sql}</pre>
            ) : (
              <div className="meta-row" style={{ marginTop: 4 }}>
                <span className="mono">SQL hash: {finding.provenance.sql_hash}</span>
              </div>
            )}
          </div>

          <div className="audit-section">
            <strong>Số liệu gốc từ Engine</strong>
            <div className="numbers-grid">
              {numberEntries.map(([key, n]) => (
                <div key={key} className="num-box">
                  <span className="num-key">{key}</span>
                  <span className="num-val">
                    {typeof n.value === "number"
                      ? n.value.toLocaleString(undefined, { maximumFractionDigits: 4 })
                      : String(n.value)}
                  </span>
                  <span className="num-meta">
                    {n.approx ? `xấp xỉ ±${(n.error ?? 0).toFixed(3)}` : "chính xác"} ·{" "}
                    {(n.sample_ratio * 100).toFixed(0)}%
                  </span>
                </div>
              ))}
            </div>
          </div>

          {guardTrace && (guardTrace.attempts?.length ?? 0) > 0 && (
            <div className="audit-section">
              <strong>Lịch sử kiểm tra Number Guard</strong>
              {guardTrace.attempts?.map((a, idx) => (
                <div key={idx} className={`attempt-box ${a.ok ? "attempt-ok" : "attempt-fail"}`}>
                  <div className="attempt-head">
                    <span>{a.stage}</span>
                    <span className={`badge ${a.ok ? "badge-ok" : "badge-err"}`}>
                      {a.ok ? "PASS" : "BLOCKED"}
                    </span>
                  </div>
                  <p className="attempt-text">{a.draft}</p>
                  <div className="chip-row">
                    {a.matched.map((m, i) => (
                      <span key={`m-${i}`} className="chip chip-ok">✓ {m}</span>
                    ))}
                    {a.unmatched.map((u, i) => (
                      <span key={`u-${i}`} className="chip chip-err">✕ {u}</span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </article>
  );
}
