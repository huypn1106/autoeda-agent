import { useState } from "react";
import Highcharts from "highcharts";
import HighchartsReact from "highcharts-react-official";
import { toHighchartsOptions } from "../charts/toHighcharts";
import type { ColumnProfile, FilterClause, Finding } from "../types";

interface Props {
  finding: Finding;
  dimensions: ColumnProfile[];
  onDrill: (opts: {
    finding_id: string;
    add_filters?: FilterClause[];
    split_by?: string;
    compare_dimension?: string;
  }) => Promise<void>;
}

const VALID_STATUSES = new Set(["verified", "fallback_template"]);

export function FindingCard({ finding, dimensions, onDrill }: Props) {
  const [filterCol, setFilterCol] = useState(dimensions[0]?.name ?? "");
  const [filterVal, setFilterVal] = useState("");
  const [targetDim, setTargetDim] = useState(dimensions[0]?.name ?? "");
  const [busy, setBusy] = useState(false);

  // Defensive UI gate: never show raw narrative if status is missing or unverified
  const isSafeNarrative = VALID_STATUSES.has(finding.narrative_status);
  const sampleRatios = Object.values(finding.numbers).map((n) => n.sample_ratio);
  const minSample = sampleRatios.length ? Math.min(...sampleRatios) : 1;
  const approxErrors = Object.entries(finding.numbers)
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
    <article className="card">
      <div className="card-header">
        <div>
          <span className="tag tag-type">{finding.analysis.type}</span>
          <span className="score">Signal: {finding.signal_score.toFixed(2)}</span>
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
          {finding.provenance.cache_hit && <span className="badge badge-cache">CACHE HIT</span>}
        </div>
      </div>

      <HighchartsReact highcharts={Highcharts} options={toHighchartsOptions(finding.chart)} />

      <p className="narrative">
        {isSafeNarrative ? finding.narrative : "[Blocked: narrative did not pass number guard]"}
      </p>

      <div className="meta-row">
        <span>Rows scanned: {finding.provenance.rows_scanned.toLocaleString()}</span>
        {approxErrors.length > 0 && (
          <span>
            Sai số xấp xỉ:{" "}
            {approxErrors.map(([k, n]) => `${k} ±${n.error?.toFixed(2)}`).join(" · ")}
          </span>
        )}
        <span>SQL hash: {finding.provenance.sql_hash}</span>
      </div>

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
