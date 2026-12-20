import { useEffect, useState } from "react";
import { FindingCard } from "./components/FindingCard";
import type { DemoDatasetOption, FilterClause, SessionResponse } from "./types";

const API_BASE = "/api";

export function App() {
  const [datasets, setDatasets] = useState<DemoDatasetOption[]>([]);
  const [selectedName, setSelectedName] = useState("events_daily");
  const [goal, setGoal] = useState("Tìm bất thường, xu hướng đổi chiều và khác biệt giữa các nhóm.");
  const [useLlm, setUseLlm] = useState(true);
  const [session, setSession] = useState<SessionResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch(`${API_BASE}/datasets`)
      .then((r) => r.json())
      .then((rows: DemoDatasetOption[]) => {
        setDatasets(rows);
        if (rows.length > 0) setSelectedName(rows[0].name);
      })
      .catch(() => setError("Không kết nối được API backend (localhost:8000)."));
  }, []);

  const handleAnalyze = async () => {
    const ds = datasets.find((d) => d.name === selectedName);
    if (!ds) return;
    setLoading(true);
    setError(null);
    try {
      const resp = await fetch(`${API_BASE}/sessions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-User-Id": "user_alice" },
        body: JSON.stringify({ dataset_ref: ds.dataset_ref, goal, use_llm: useLlm }),
      });
      if (!resp.ok) throw new Error(await resp.text());
      const data: SessionResponse = await resp.json();
      setSession(data);
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  };

  const handleDrill = async (opts: {
    finding_id: string;
    add_filters?: FilterClause[];
    split_by?: string;
    compare_dimension?: string;
  }) => {
    if (!session) return;
    setError(null);
    try {
      const resp = await fetch(`${API_BASE}/sessions/${session.session_id}/drill`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...opts, use_llm: useLlm }),
      });
      if (!resp.ok) throw new Error(await resp.text());
      const newFinding = await resp.json();
      setSession((prev) =>
        prev ? { ...prev, findings: [newFinding, ...prev.findings] } : prev
      );
    } catch (err) {
      setError(String(err));
    }
  };

  const dimensions = (session?.profile.columns ?? []).filter(
    (c) => c.role === "dimension" && !c.is_constant
  );

  return (
    <div className="page">
      <header className="header">
        <h1>AutoEDA MVP Demo</h1>
        <p>Engine tính toàn bộ con số · Number Guard chặn mọi số chưa kiểm chứng</p>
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
          Dùng LLM (Qwen local)
        </label>
        <button className="primary-btn" onClick={handleAnalyze} disabled={loading || datasets.length === 0}>
          {loading ? "Đang chạy..." : "Analyze"}
        </button>
      </section>

      {error && <div className="error-box">{error}</div>}

      {session && (
        <>
          <section className="summary-bar">
            <div>
              <strong>Session:</strong> {session.session_id} ·{" "}
              <strong>Rows:</strong> {session.profile.row_count.toLocaleString()} ·{" "}
              <strong>Plan valid:</strong> {(session.plan.valid_rate * 100).toFixed(0)}%
              {session.profile.missing_partitions && session.profile.missing_partitions.length > 0 && (
                <span className="warn-inline">
                  {" "}
                  · Thiếu partition: {session.profile.missing_partitions.join(", ")}
                </span>
              )}
            </div>
            <p>{session.summary}</p>
          </section>

          <main className="grid">
            {session.findings.map((f) => (
              <FindingCard
                key={f.finding_id}
                finding={f}
                dimensions={dimensions}
                onDrill={handleDrill}
              />
            ))}
          </main>
        </>
      )}
    </div>
  );
}
export default App;
