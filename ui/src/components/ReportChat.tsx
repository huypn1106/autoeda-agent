import { useEffect, useRef, useState } from "react";
import type { ConversationTurn, ReportResponse } from "../types";

interface Props {
  report: ReportResponse | null;
  focusFindingId: string | null;
  asking: boolean;
  onClearFocus: () => void;
  onAsk: (question: string) => Promise<void>;
  onConfirmTurn: (turnId: string) => Promise<void>;
}

const SUGGESTIONS = [
  "Giải thích finding này",
  "Số này tính thế nào?",
  "Giảm bao nhiêu %?",
  "Tại sao giảm?",
  "Tách theo app_version",
  "Ghim cái này",
  "Dự báo tháng sau",
];

function TurnItem({
  turn,
  onPickOption,
  onConfirm,
}: {
  turn: ConversationTurn;
  onPickOption: (opt: string) => void;
  onConfirm: (turnId: string) => void;
}) {
  return (
    <div className="chat-turn">
      <div className="chat-user-msg">
        <span>{turn.user_text}</span>
        {turn.focus?.finding_id && (
          <span className="chat-focus-tag">@{turn.focus.finding_id}</span>
        )}
      </div>

      <div className="chat-action-chip">
        <code>{turn.action.chip}</code>
        {turn.new_version != null && (
          <span className="chat-ver-tag">
            v{turn.base_version} → v{turn.new_version}
          </span>
        )}
      </div>

      <div className={`chat-assistant-msg kind-${turn.result.kind}`}>
        <div className="chat-msg-text">{turn.result.answer}</div>
        <div className="chat-meta">
          <span
            className={`badge ${
              turn.result.narrative_status === "verified" ? "badge-ok" : "badge-warn"
            }`}
          >
            {turn.result.narrative_status}
          </span>
          {(turn.result.labels ?? []).map((lb) => (
            <span key={lb} className="chat-label">
              {lb}
            </span>
          ))}
          {turn.elapsed_ms != null && (
            <span className="chat-ms">{Math.round(turn.elapsed_ms)}ms</span>
          )}
        </div>

        {turn.result.options && turn.result.options.length > 0 && (
          <div className="chat-options">
            {turn.result.options.map((opt) => (
              <button
                key={opt}
                type="button"
                className="chat-opt-btn"
                onClick={() => onPickOption(opt)}
              >
                {opt}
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
      </div>
    </div>
  );
}

export function ReportChat({
  report,
  focusFindingId,
  asking,
  onClearFocus,
  onAsk,
  onConfirmTurn,
}: Props) {
  const [input, setInput] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [report?.turns.length, asking]);

  const submit = async (text: string) => {
    const q = text.trim();
    if (!q || !report || asking) return;
    setInput("");
    await onAsk(q);
  };

  if (!report) {
    return (
      <div className="chat-empty">
        Chạy <strong>Analyze (Live)</strong> trước để tạo Report v1, sau đó hỏi tiếp trực tiếp tại đây.
      </div>
    );
  }

  return (
    <div className="chat-wrap">
      <div className="chat-top">
        <div className="chat-report-meta">
          <strong>{report.report_id}</strong>
          <span className="dbg-count-pill">v{report.version}</span>
        </div>
        {focusFindingId ? (
          <span className="chat-focus-pill">
            Focus: <strong>{focusFindingId}</strong>
            <button type="button" onClick={onClearFocus} title="Bỏ focus">
              ×
            </button>
          </span>
        ) : (
          <span className="chat-focus-hint">Click 1 card bên trái để chọn focus</span>
        )}
      </div>

      <div className="chat-suggestions">
        {SUGGESTIONS.map((s) => (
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

      <div className="chat-messages">
        {report.turns.length === 0 ? (
          <div className="chat-empty small">
            Thử hỏi giải thích, nguồn gốc số liệu, tính % thay đổi, tách theo cột, hoặc “tại sao giảm?”.
          </div>
        ) : (
          report.turns.map((t) => (
            <TurnItem
              key={t.turn_id}
              turn={t}
              onPickOption={(opt) => {
                const token = opt.includes(":") ? opt.split(":")[0].trim() : opt;
                submit(`Dùng ${token}`);
              }}
              onConfirm={(tid) => onConfirmTurn(tid)}
            />
          ))
        )}
        {asking && <div className="chat-loading">Đang phân loại intent & xử lý lượt hỏi...</div>}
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
          placeholder="Hỏi tiếp trên report (vd: tách theo app_version)..."
          disabled={asking}
        />
        <button type="submit" disabled={asking || !input.trim()}>
          Gửi
        </button>
      </form>
    </div>
  );
}
