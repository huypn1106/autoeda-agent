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
    type: "distribution" | "correlation" | "segment_compare" | "anomaly" | "trend";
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
  };
}

export interface ColumnProfile {
  name: string;
  dtype: string;
  role: "time" | "id" | "measure" | "dimension";
  null_rate: number;
  distinct_count: { value: number | null; approx: boolean; error: number | null };
  is_constant?: boolean;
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
    accepted: Array<Record<string, unknown>>;
    rejected: Array<Record<string, unknown>>;
    valid_rate: number;
  };
  findings: Finding[];
}
