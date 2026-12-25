import { useEffect, useRef, useState } from "react";
import type { ConversationTurn, ReportResponse } from "../types";

interface Props {
  report: ReportResponse | null;
  focusFindingId: string | null;
  asking: boolean;
  onSelectFocus: (findingId: string) => void;
  onClearFocus: () => void;
  onAsk: (question: string, overrideFocusId?: string | null) => Promise<void>;
  onConfirmTurn: (turnId: string) => Promise<void>;
}

const TYPE_LABELS: Record<string, string> = {
  distribution: "Phân phối",
  correlation: "Tương quan",
  segment_compare: "So sánh nhóm",
  anomaly: "Bất thường",
  trend: "Xu hướng",
  contribution: "Phân rã đóng góp",
};

function findingDisplayTitle(report: ReportResponse, findingId: string): string {
  const entry = report.hydrated_findings.find((h) => h.finding_id === findingId);
  if (!entry) return findingId;
  const chartTitle = entry.finding.chart?.title;
  if (chartTitle) return chartTitle.length > 34 ? `${chartTitle.slice(0, 34)}…` : chartTitle;
  return TYPE_LABELS[entry.finding.analysis.type] ?? entry.finding.analysis.type;
}

function buildDynamicSuggestions(
  report: ReportResponse,
  focusFindingId: string | null
): string[] {
  const cols = report.profile?.columns ?? [];
  const dims = cols.filter((c) => c.role === "dimension" && !c.is_constant);
  const measures = cols.filter((c) => c.role === "measure" && !c.is_constant);
  const hasTime = cols.some((c) => c.role === "time");

  const focusEntry = report.hydrated_findings.find((h) => h.finding_id === focusFindingId);
  const focus = focusEntry?.finding;

  const usedDims = new Set(
    report.hydrated_findings
      .filter((h) => h.finding.analysis.type === "segment_compare")
      .map((h) => String(h.finding.analysis.params.dimension ?? ""))
  );
  const nextDim = dims.find((d) => !usedDims.has(d.name)) ?? dims[0];

  const list: string[] = [];
  if (focus) {
    list.push("Giải thích biểu đồ này");
    list.push("Số này tính thế nào?");
    const keys = Object.keys(focus.numbers ?? {});
    if (
      (keys.includes("before_mean") && keys.includes("after_mean")) ||
      (keys.includes("rest_mean") && keys.includes("top_mean")) ||
      (keys.includes("total_before") && keys.includes("total_after"))
    ) {
      list.push("Chênh lệch bao nhiêu %?");
    }
    if (nextDim) list.push(`Tách theo ${nextDim.name}`);
    list.push("Ghim card này");
  } else {
    list.push("Tổng quan report có gì nổi bật?");
    if (nextDim) list.push(`So sánh theo ${nextDim.name}`);
    if (hasTime && dims.length > 0) list.push("Tại sao giảm?");
    if (measures[0]) list.push(`Min, max, p95 của ${measures[0].name}?`);
  }
  return list.slice(0, 5);
}

function TurnItem({
  report,
  turn,
  onPickOption,
  onConfirm,
}: {
  report: ReportResponse;
  turn: ConversationTurn;
  onPickOption: (opt: string) => void;
  onConfirm: (turnId: string) => void;
}) {
  const [showTech, setShowTech] = useState(false);
  const focusTitle = turn.focus?.finding_id
    ? findingDisplayTitle(report, turn.focus.finding_id)
    : null;

  const formatOptionLabel = (opt: string): string => {
    if (opt.includes(":")) {
      const fid = opt.split(":")[0].trim();
      const label = findingDisplayTitle(report, fid);
      if (label !== fid) return label;
    }
    return opt;
  };

  return (
    <div className="chat-turn">
      <div className="chat-user-msg">
        <span>{turn.user_text}</span>
        {focusTitle && <span className="chat-focus-tag">Đang xem: {focusTitle}</span>}
      </div>

      <div className={`chat-assistant-msg kind-${turn.result.kind}`}>
        <div className="chat-msg-text">{turn.result.answer}</div>

        {turn.result.options && turn.result.options.length > 0 && (
          <div className="chat-options">
            {turn.result.options.map((opt) => (
              <button
                key={opt}
                type="button"
                className="chat-opt-btn"
                onClick={() => onPickOption(opt)}
              >
                {formatOptionLabel(opt)}
              </button>
            ))}
          </div>
        )}

        {turn.result.kind === "awaiting_confirmation" && turn.action.requires_confirmation && (
          <button
            type="button"
            className="chat-confirm-btn"
            onClick={() => onConfirm(turn.turn_id)}
          >
            Xác nhận chạy (~{(turn.action.cost?.estimated_rows ?? 0).toLocaleString()} dòng)
          </button>
        )}

        <div className="chat-meta">
          <span
            className={`chat-trust-dot ${
              turn.result.narrative_status === "verified" ? "ok" : "warn"
            }`}
          >
            {turn.result.narrative_status === "verified" ? "Đã kiểm số" : "Template an toàn"}
          </span>
          {turn.new_version != null && (
            <span className="chat-ver-tag">
              v{turn.base_version} → v{turn.new_version}
            </span>
          )}
          <button
            type="button"
            className="chat-tech-toggle"
            onClick={() => setShowTech((v) => !v)}
          >
            {showTech ? "Ẩn chi tiết" : "Chi tiết"}
          </button>
        </div>

        {showTech && (
          <div className="chat-tech-box">
            <code>{turn.action.chip}</code>
            <div className="chat-tech-row">
              {turn.elapsed_ms != null && <span>{Math.round(turn.elapsed_ms)}ms</span>}
              {(turn.result.labels ?? []).map((lb) => (
                <span key={lb} className="chat-label">
                  {lb}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function ReportChat({
  report,
  focusFindingId,
  asking,
  onSelectFocus,
  onClearFocus,
  onAsk,
  onConfirmTurn,
}: Props) {
  const [input, setInput] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [report?.turns.length, asking]);

  const submit = async (text: string, overrideFocusId?: string | null) => {
    const q = text.trim();
    if (!q || !report || asking) return;
    setInput("");
    await onAsk(q, overrideFocusId);
  };

  if (!report) {
    return (
      <div className="chat-empty">
        Chạy <strong>Analyze (Live)</strong> để tạo báo cáo, sau đó hỏi tiếp trực tiếp tại đây.
      </div>
    );
  }

  const focusTitle = focusFindingId ? findingDisplayTitle(report, focusFindingId) : null;

  return (
    <div className="chat-wrap">
      <div className="chat-scope-bar">
        <button
          type="button"
          className={`scope-pill ${!focusFindingId ? "active" : ""}`}
          onClick={onClearFocus}
        >
          Toàn bộ report
        </button>
        {focusTitle && (
          <span className="scope-pill active focus-pill" title={focusTitle}>
            <span className="scope-pill-text">{focusTitle}</span>
            <button type="button" onClick={onClearFocus} title="Quay về Toàn bộ report">
              ×
            </button>
          </span>
        )}
        <span className="chat-ver-pill">v{report.version}</span>
      </div>

      <div className="chat-messages">
        {report.turns.length === 0 ? (
          <div className="chat-welcome">
            <strong>Hỏi tự do về toàn bộ báo cáo</strong>
            <p>
              Không cần chọn card trước. Nếu muốn hỏi sâu một biểu đồ cụ thể, bấm{" "}
              <em>“Hỏi về card này”</em> trên card bên trái.
            </p>
            <div className="chat-suggestions inline">
              {buildDynamicSuggestions(report, focusFindingId).map((s) => (
                <button
                  key={s}
                  type="button"
                  disabled={asking}
                  onClick={() => submit(s)}
                  className="chat-sugg-btn"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <>
            {report.turns.map((t) => (
              <TurnItem
                key={t.turn_id}
                report={report}
                turn={t}
                onPickOption={(opt) => {
                  const hasId = opt.includes(":");
                  const token = hasId ? opt.split(":")[0].trim() : opt;
                  const existsAsFinding =
                    hasId && report.hydrated_findings.some((h) => h.finding_id === token);
                  if (existsAsFinding) {
                    onSelectFocus(token);
                    submit("Giải thích biểu đồ này", token);
                  } else {
                    submit(`Dùng ${token}`);
                  }
                }}
                onConfirm={(tid) => onConfirmTurn(tid)}
              />
            ))}
            <div className="chat-suggestions compact">
              {buildDynamicSuggestions(report, focusFindingId).map((s) => (
                <button
                  key={s}
                  type="button"
                  disabled={asking}
                  onClick={() => submit(s)}
                  className="chat-sugg-btn"
                >
                  {s}
                </button>
              ))}
            </div>
          </>
        )}
        {asking && <div className="chat-loading">Đang phân tích câu hỏi...</div>}
        <div ref={endRef} />
      </div>

      <form
        className="chat-input-bar"
        onSubmit={(e) => {
          e.preventDefault();
          submit(input);
        }}
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={
            focusTitle
              ? `Hỏi về "${focusTitle}"...`
              : "Hỏi bất kỳ về báo cáo (vd: tại sao giảm, so sánh theo region)..."
          }
          disabled={asking}
        />
        <button type="submit" disabled={asking || !input.trim()}>
          Gửi
        </button>
      </form>
    </div>
  );
}
