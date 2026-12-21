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
      onClick={() => onFocus?.()}
    >
      <div className="card-header">
        <div className="card-tags">
          <span className="tag tag-type">{finding.analysis.type}</span>
          <span className="score">Signal: {finding.signal_score.toFixed(2)}</span>
          {finding.direction && <span className="tag tag-dir">{finding.direction}</span>}
          {isFocused && <span className="tag tag-focus">FOCUS</span>}
          {pinned && <span className="tag tag-pin">PINNED</span>}
          {hidden && <span className="tag tag-filter">HIDDEN</span>}
          {originTurnId && <span className="tag tag-drill">Turn {originTurnId}</span>}
          {parentFindingId && (
            <span className="tag tag-drill">Drill từ {parentFindingId}</span>
          )}
          {finding.filters.length > 0 && (
            <span className="tag tag-filter">
              {finding.filters.map((f) => `${f.col}${f.op}${String(f.value)}`).join(", ")}
            </span>
          )}
        </div>
        <div className="badges">
          <span className={`badge ${finding.narrative_status === "verified" ? "badge-ok" : "badge-warn"}`}>
            {finding.narrative_status}
          </span>
          <span className="badge badge-neutral">
            {minSample < 1 ? `Sample ${(minSample * 100).toFixed(0)}%` : "Exact 100%"}
          </span>
          <span className="badge badge-neutral">{finding.provenance.engine}</span>
          {finding.provenance.elapsed_ms != null && (
            <span className="badge badge-neutral">{Math.round(finding.provenance.elapsed_ms)}ms</span>
          )}
          {finding.provenance.cache_hit && <span className="badge badge-cache">CACHE HIT</span>}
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

      {onPatch && (
        <div className="card-edit-row" onClick={(e) => e.stopPropagation()}>
          <button type="button" className="mini-btn" onClick={() => onPatch({ pin: !pinned })}>
            {pinned ? "Bỏ ghim" : "Ghim"}
          </button>
          <button type="button" className="mini-btn" onClick={() => onPatch({ hide: !hidden })}>
            {hidden ? "Hiện lại" : "Ẩn"}
          </button>
          <button type="button" className="mini-btn" onClick={() => setShowNoteBox((v) => !v)}>
            Ghi chú
          </button>
          <span className="mono tiny-id">{finding.finding_id}</span>
          {showNoteBox && (
            <div className="note-inline-form">
              <input
                value={noteInput}
                onChange={(e) => setNoteInput(e.target.value)}
                placeholder="Nhập ghi chú..."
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
        </div>
      )}

      <div className="meta-row">
        <span>Rows scanned: {finding.provenance.rows_scanned.toLocaleString()}</span>
        {approxErrors.length > 0 && (
          <span>
            Sai số xấp xỉ:{" "}
            {approxErrors.map(([k, n]) => `${k} ±${n.error?.toFixed(2)}`).join(" · ")}
          </span>
        )}
        <span className="mono">SQL: {finding.provenance.sql_hash}</span>
        <button
          type="button"
          className="link-btn"
          onClick={() => setShowAudit((v) => !v)}
        >
          {showAudit ? "Ẩn số liệu gốc" : "Xem số liệu & Audit"}
        </button>
      </div>

      {showAudit && (
        <div className="audit-drawer">
          <div className="audit-section">
            <strong>Số liệu gốc từ Engine (`finding.numbers`)</strong>
            <div className="numbers-grid">
              {numberEntries.map(([key, n]) => (
                <div key={key} className="num-box">
                  <span className="num-key">{key}</span>
                  <span className="num-val">
                    {typeof n.value === "number" ? n.value.toLocaleString(undefined, { maximumFractionDigits: 4 }) : String(n.value)}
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

      {dimensions.length > 0 && (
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
            Lọc giá trị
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
              Tách theo cột
            </button>
          )}
          <button
            disabled={busy || !targetDim}
            onClick={() => runDrill({ finding_id: finding.finding_id, compare_dimension: targetDim })}
          >
            So sánh segment
          </button>
        </div>
      )}
    </article>
  );
}
