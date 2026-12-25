export type DatasetRef =
  | { kind: "doris"; db: string; table: string; partitions?: Record<string, [string, string]> }
  | { kind: "parquet"; path: string; partitions?: Record<string, [string, string]> };

export interface DemoDatasetOption {
  name: string;
  label: string;
  dataset_ref: DatasetRef;
}

export interface ChartAnnotation {
  kind: "spike" | "change_point" | "threshold" | "note";
  x: string | number;
  y?: number | null;
  label: string;
}

export interface ChartSpec {
  type: "bar" | "column" | "line" | "area" | "scatter" | "heatmap";
  title: string;
  x: string;
  y: string;
  series: Array<{ name: string; field: string; type?: string | null }>;
  data: Array<Record<string, unknown>>;
  annotations?: ChartAnnotation[];
}

export interface FindingNumber {
  value: number;
  approx: boolean;
  error?: number | null;
  sample_ratio: number;
}

export interface FilterClause {
  col: string;
  op: "=" | "!=" | ">" | ">=" | "<" | "<=" | "in";
  value: unknown;
}

export interface Finding {
  finding_id: string;
  session_id: string;
  analysis: {
    type: "distribution" | "correlation" | "segment_compare" | "anomaly" | "trend" | "contribution";
    params: Record<string, unknown>;
  };
  filters: FilterClause[];
  numbers: Record<string, FindingNumber>;
  signal_score: number;
  direction?: string | null;
  chart: ChartSpec;
  narrative: string;
  narrative_status: "verified" | "fallback_template";
  provenance: {
    engine: "doris" | "spark" | "duckdb";
    sql_hash: string;
    rows_scanned: number;
    cache_hit: boolean;
    elapsed_ms?: number | null;
    sql?: string | null;
    sample_method?: string | null;
    model?: string | null;
  };
}

export interface ColumnProfile {
  name: string;
  dtype: string;
  role: "time" | "id" | "measure" | "dimension";
  null_rate: number;
  distinct_count: { value: number | null; approx: boolean; error: number | null };
  is_constant?: boolean;
  min_value?: number | string | null;
  max_value?: number | string | null;
  quantiles?: Record<string, { value: number | null; approx: boolean; error: number | null }>;
}

export interface PlanItem {
  type: string;
  params: Record<string, unknown>;
  reason?: string;
}

export interface RejectedPlanItem {
  item: Record<string, unknown>;
  error: string;
}

export interface GuardAttempt {
  stage: string;
  draft: string;
  ok: boolean;
  matched: string[];
  unmatched: string[];
}

export interface RankingItem {
  finding_id: string;
  analysis_type: string;
  signal_score: number;
  direction?: string | null;
  narrative_status: "verified" | "fallback_template";
  engine: string;
  title: string;
}

export type PipelineStepId = "profile" | "plan" | "engine" | "guard" | "synthesize";
export type DebugStepId = PipelineStepId | "drill" | "conv_context" | "conv_intent" | "conv_validate";

export interface TraceEvent {
  ts_ms: number;
  step: DebugStepId;
  status: "running" | "done";
  elapsed_ms?: number;
  // profile
  dataset_ref?: DatasetRef;
  row_count?: number;
  row_count_exact?: boolean;
  sample_ratio?: number;
  column_count?: number;
  role_counts?: Record<string, number>;
  partitions_scanned?: string[];
  missing_partitions?: string[];
  // plan
  goal?: string;
  use_llm?: boolean;
  source?: "llm" | "heuristic" | "llm_fallback";
  error?: string | null;
  accepted?: PlanItem[];
  rejected?: RejectedPlanItem[];
  total_proposed?: number;
  valid_rate?: number;
  debug?: {
    source?: string;
    system_prompt?: string;
    user_prompt?: string;
    raw_output?: unknown;
    attempts?: number;
    profile_summary?: string;
  };
  // engine / guard / drill
  finding_id?: string;
  parent_finding_id?: string;
  analysis_type?: string;
  params?: Record<string, unknown>;
  filters?: FilterClause[];
  engine?: string;
  rows_scanned?: number;
  sql_hash?: string;
  sql?: string;
  numbers_preview?: Record<string, unknown>;
  signal_score?: number;
  direction?: string;
  numbers_count?: number;
  explain_warnings?: string[];
  cache_hit?: boolean;
  mode?: "llm" | "template";
  attempts?: GuardAttempt[];
  final_status?: "verified" | "fallback_template";
  final_narrative?: string;
  prompt?: { system: string; user: string } | null;
  // synthesize
  candidate_count?: number;
  total?: number;
  verified?: number;
  fallback_template?: number;
  ranking?: RankingItem[];
  // conversation trace
  focus_finding_id?: string | null;
  recent_turns?: number;
  user_text?: string;
  intent?: Record<string, unknown>;
  chip?: string;
  options?: string[];
}

export interface ReportNote {
  finding_id: string;
  text: string;
  user: string;
  created_at: string;
}

export interface HydratedFindingEntry {
  finding_id: string;
  pinned: boolean;
  hidden: boolean;
  order: number;
  origin_turn_id?: string | null;
  finding: Finding;
  notes: ReportNote[];
}

export interface ReportVersionMeta {
  version: number;
  parent_version: number | null;
  change_kind: "initial" | "analysis" | "edit";
  created_by_turn?: string | null;
  finding_count: number;
  created_at: string;
}

export interface ConversationTurn {
  turn_id: string;
  report_id: string;
  base_version: number;
  new_version?: number | null;
  user_text: string;
  focus?: { finding_id?: string | null } | null;
  intent: {
    intent: string;
    slots: Record<string, unknown>;
    needs_clarification: boolean;
    clarify_reason?: string | null;
  };
  action: {
    kind: string;
    chip: string;
    cost?: { engine?: string; estimated_rows?: number };
    requires_confirmation?: boolean;
    confirmed?: boolean;
  };
  result: {
    kind: "new_findings" | "answer" | "clarify" | "refused" | "edited" | "awaiting_confirmation";
    finding_ids: string[];
    answer: string;
    narrative_status: "verified" | "fallback_template";
    options?: string[];
    derived_numbers?: Record<string, unknown>;
    labels?: string[];
  };
  elapsed_ms?: number | null;
  created_at: string;
}

export interface ReportResponse {
  report_id: string;
  version: number;
  parent_version: number | null;
  session_id: string;
  user_id: string;
  dataset_ref: DatasetRef;
  summary: { text: string; narrative_status: "verified" | "fallback_template" };
  profile?: SessionResponse["profile"];
  hydrated_findings: HydratedFindingEntry[];
  notes: ReportNote[];
  versions: ReportVersionMeta[];
  turns: ConversationTurn[];
  created_by_turn?: string | null;
  change_kind?: "initial" | "analysis" | "edit";
  created_at: string;
}

export interface ReportDiff {
  report_id: string;
  from_version: number;
  to_version: number;
  added_finding_ids: string[];
  removed_finding_ids: string[];
  changed_findings: Array<{ finding_id: string; changes: Record<string, { from: unknown; to: unknown }> }>;
  added_notes: ReportNote[];
}

export interface SessionResponse {
  session_id: string;
  user_id: string;
  dataset_ref: DatasetRef;
  goal: string;
  status: string;
  summary: string;
  profile: {
    row_count: number;
    partitions_scanned: string[];
    missing_partitions?: string[];
    columns: ColumnProfile[];
  };
  plan: {
    accepted: PlanItem[];
    rejected: RejectedPlanItem[];
    valid_rate: number;
    source?: "llm" | "heuristic" | "llm_fallback";
    error?: string | null;
  };
  findings: Finding[];
  trace?: TraceEvent[];
  total_elapsed_ms?: number;
  drill_links?: Record<string, string>;
}
