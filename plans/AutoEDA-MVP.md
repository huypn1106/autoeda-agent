# AutoEDA MVP demo — plan chạy local

Dec 20, 2026 · @Huy Phạm Ngọc

## Mục tiêu demo

Demo chạy toàn bộ luồng AutoEDA trên một máy, với data tự sinh có đáp án biết trước, trong khoảng 20–25 ngày công. Mục đích không phải làm sản phẩm đẹp mà là kiểm chứng luồng và các contract trước khi vào dự án thật.

Luồng cần chạy được đầu–cuối: `dataset_ref` → `profile()` → Planner chọn từ enum → các worker (engine tính số, LLM diễn giải, kiểm tra số) → Synthesizer xếp hạng → session drill-down → UI.

Demo phải trả lời được các câu hỏi này, mỗi câu gắn với một quyết định cần chốt trước cuối T02:

| Câu hỏi demo trả lời | Giúp chốt quyết định |
| --- | --- |
| Qwen local có trả plan đúng schema ổn định khi bị ép bằng enum không? | Danh mục phân tích v1 (QĐ 3) |
| Hàm xấp xỉ và sampling sai bao nhiêu so với tính chính xác? | Chính sách sampling, mục tiêu sai số (QĐ 2, 5) |
| Ở cỡ dữ liệu nào thì nên chuyển từ Doris sang Spark? | Ngưỡng Doris → Spark (QĐ 2) |
| Một `dataset_ref` cho cả bảng Doris lẫn parquet có gọn không? | Phạm vi dataset\_ref v1 (QĐ 1) |
| Bộ kiểm tra số chặn được số bịa mà không chặn nhầm quá nhiều? | Cổng chất lượng diễn giải (QĐ 5) |
| UI cần gì riêng, hay chỉ là các finding card nhúng được? | UI đứng riêng hay nhúng (QĐ 4) |

Tiêu chí xong:

- `make up && make seed && make demo` dựng toàn bộ stack và chạy được trên máy sạch.
- `analyze()` trên 4 dataset tổng hợp trả finding có số liệu, ChartSpec và diễn giải.
- Không con số nào chưa qua kiểm tra được hiển thị lên UI.
- Drill-down trên UI tạo finding mới trong cùng session.
- `make eval` in ra báo cáo đủ 5 tầng chất lượng và fail khi tụt dưới ngưỡng.

## Stack local

Mọi thành phần trong kiến trúc đều có bản thay thế chạy bằng Docker Compose. Thành phần nào giữ nguyên công nghệ thật thì code viết ở demo dùng lại được khi vào dự án thật.

| Thành phần prod | Bản local trong demo | Giữ công nghệ thật? |
| --- | --- | --- |
| Doris cluster + workload group | Doris 1 FE + 1 BE trên Docker, tạo workload group `autoeda` | Có — SQL template dùng lại được |
| Parquet trên HDFS | Thư mục parquet local, chia partition theo `dt` | Gần — đổi `file://` sang `hdfs://` |
| Spark trên YARN | PySpark `local[*]` | Có — cùng API |
| Tính chính xác để so sánh | DuckDB, chỉ dùng làm oracle trong test | Chỉ để test |
| LLM Gateway | LiteLLM proxy trước Qwen local (endpoint kiểu OpenAI) | Gần — đổi base URL |
| Identity | Header `X-User-Id` + virtual key của LiteLLM mỗi user | Không — stub |
| Tracing, audit | Langfuse self-host; LiteLLM gửi trace qua callback | Có |
| Harness library | Package Python `harness/` cài kiểu editable, các module khác import chứ không copy | Mô phỏng |
| Profile store, session | Postgres | Có thể |
| Cache kết quả | Redis, key = hash(dataset\_ref, analysis, params, filters, partition) | Có thể |
| API | FastAPI (REST) + MCP server bằng Python MCP SDK | Có |
| UI | React + Vite + Highcharts, đọc ChartSpec | Có |
| Lớp Context của StatsCenter | Bảng `context_sink` trong Postgres để AutoEDA ghi profile vào | Không — stub |

Hai điểm cần làm đúng ngay từ đầu:

- **Planner phải dùng guided decoding** (JSON schema hoặc grammar) của server LLM, không chỉ dặn trong prompt. vLLM, llama.cpp server và Ollama đều có chế độ này. Đây là cách áp nguyên tắc 2 bằng cấu trúc thay vì nhờ LLM tự giác.
- **Doris trên Docker khá nặng.** Nếu máy không đủ RAM, chạy demo ở scale `small` hoặc tạm chỉ dùng Spark local cho mọi dataset, nhưng giữ interface `Backend` để thêm Doris sau.

## Kiến trúc demo và cấu trúc repo

Demo giữ đủ 8 thành phần của kiến trúc gốc; chỉ Planner, Worker và Synthesizer gọi LLM, còn engine và profiler hoàn toàn deterministic.

*Diagram: Engine tính mọi con số; LLM chỉ chọn phân tích và viết lời (kiến trúc demo · 8 thành phần, 3 backend)*

Drill-down không có đường riêng: Session thêm bộ lọc vào params rồi gọi lại đúng worker đó, kết quả lấy từ cache nếu trùng key.

Worker chạy bằng `asyncio.gather` với semaphore giới hạn số lời gọi LLM cùng lúc; chưa cần hàng đợi job cho demo. Cấu trúc repo dạng monorepo, mỗi thư mục ứng với một thành phần:

```
autoeda-demo/
  docker-compose.yml     # doris, postgres, redis, litellm, langfuse
  Makefile               # up, seed, demo, eval
  contracts/             # JSON Schema: dataset_ref, profile.v1, plan, finding, chartspec
  harness/               # "thư viện nội bộ": llm client, structured output, tracing, number_guard
  engine/
    backends/            # doris.py, spark.py, duckdb_exact.py — chung interface Backend
    templates/           # SQL Jinja cho từng loại phân tích
    router.py            # chọn backend, EXPLAIN guard, sampling
    stats/               # MAD z-score, CUSUM, Cohen's d, Pearson từ tổng
  profiler/              # profile() + profile store
  agent/
    planner.py
    workers/             # distribution, correlation, segment_compare, anomaly, trend
    synthesizer.py
  session/               # open / drill / close, cache
  api/                   # FastAPI routes + MCP server
  ui/                    # React + Vite + Highcharts
  datagen/               # generator + answers.yaml
  eval/                  # golden plan, metric runner, reports/
```

`engine/` không được import gì từ `agent/` hay `harness/` LLM client; thêm một test kiểm tra import để giữ ranh giới này bằng cấu trúc.

## Dữ liệu giả

Demo dùng 5 dataset tự sinh, mỗi cái có hình dạng khác nhau và một file `answers.yaml` ghi sẵn các pattern đã cài. Generator viết bằng numpy + pyarrow, có seed cố định để chạy lại ra cùng data.

| Dataset | Hình dạng | Nằm ở | Pattern cài sẵn |
| --- | --- | --- | --- |
| `events_daily` | Dài, chuỗi thời gian theo ngày, \~10 cột | Doris, partition theo `dt` | Chu kỳ tuần; trend đổi hướng từ một ngày cố định; 2 ngày spike; segment `platform=android, app_version=X` tụt sau một ngày |
| `users_wide` | Rộng, \~200 cột | Doris | Vài cặp cột tương quan mạnh (r ≈ 0.8, −0.6); cột null 40%; cột hằng; cột id; cột cardinality rất cao |
| `transactions` | Nhiều cột phân loại | Doris | `amount` lệch phải (lognormal); một `region` có trung bình gấp đôi; outlier cài sẵn; một category hiếm chiếm < 0.1% |
| `sessions_pq` | Lớn nhất, partition theo `dt` | Parquet local | Chu kỳ giờ trong ngày; một partition bị thiếu data (độ tươi); đủ lớn để buộc router chọn Spark |
| `noise_only` | Ngẫu nhiên thuần | Doris | Không có pattern nào. Dùng để đo finding giả: mọi finding “mạnh” ở đây là sai |

Generator nhận `--scale small|medium|large` (gợi ý 1M / 10M / 100M dòng cho dataset lớn nhất). Data nạp vào Doris bằng Stream Load với format parquet. Cố ý thêm null, giá trị bẩn và phân phối lệch để data không quá sạch so với thật.

Ví dụ một mục trong `answers.yaml`:

```yaml
- id: ev_android_drop
  dataset: events_daily
  kind: segment_compare        # hoặc anomaly / trend / correlation / distribution
  where: {platform: android, app_version: "5.2.0"}
  measure: events
  after: 2026-11-15
  expect: {direction: down, min_effect: 0.5}
```

Eval coi một pattern là “tìm ra” khi có finding cùng loại, cùng cột, cùng chiều và nằm trong top 10 sau khi Synthesizer xếp hạng.

## Contracts

Tất cả contract viết thành JSON Schema trong `contracts/` và được chốt ở phase 0, trước khi viết code. Pydantic model sinh từ schema, nên API, worker và UI cùng dùng một nguồn.

**dataset\_ref** — một kiểu chung cho cả hai loại nguồn:

```json
{"kind": "doris", "db": "demo", "table": "events_daily",
 "partitions": {"dt": ["2026-11-01", "2026-11-30"]}}

{"kind": "parquet", "path": "file:///data/sessions_pq",
 "partitions": {"dt": ["2026-11-01", "2026-11-30"]}}
```

**Profile JSON v1** — đúng ba cấp như tài liệu kiến trúc: cấp dataset (số dòng, `row_count_exact`, `sample_ratio`, partition đã quét, `computed_at`), cấp cột (kiểu, `role` ∈ time / id / measure / dimension, null rate, distinct HLL, top-K, min/max, quantile, độ tươi) và trường `error` đi kèm mọi số xấp xỉ. Field `schema_version: "1"` bắt buộc.

**Analysis enum v1** — 5 loại, mỗi loại có tham số cố định. Engine chỉ tổng hợp xuống kết quả nhỏ; phần thống kê tính bằng code Python trên kết quả đó.

| Loại | Tham số | Engine tính gì | Code tính gì | Điểm tín hiệu |
| --- | --- | --- | --- | --- |
| `distribution` | `column` | Histogram, `percentile_approx`, top-K, HLL | Skew, đuôi dài, tỷ lệ outlier | Skew, tỷ lệ outlier |
| `correlation` | `columns` (tối đa N) | Tổng x, x², xy theo cặp | Ma trận Pearson | \|r\| |
| `segment_compare` | `measure`, `dimension`, `agg` | count, sum, sum² theo segment | Mean, Cohen’s d so với phần còn lại | \|d\| × trọng số cỡ mẫu |
| `anomaly` | `time_col`, `measure`, `grain`, `split_by?` | Chuỗi đã tổng hợp theo grain | Robust z-score (MAD) sau khi bỏ chu kỳ tuần | \|z\| lớn nhất |
| `trend` | `time_col`, `measure`, `grain` | Chuỗi đã tổng hợp theo grain | Slope, change point đơn giản (CUSUM) | Độ lớn thay đổi chuẩn hoá |

Pearson tính từ các tổng thay vì hàm `corr` riêng của engine, nên cùng một template chạy được trên Doris, Spark và DuckDB.

**Plan** — output của Planner, bị ép bằng guided decoding:

```json
{"analyses": [
  {"type": "segment_compare",
   "params": {"measure": "amount", "dimension": "region", "agg": "mean"},
   "reason": "amount là measure chính, region có 12 giá trị"}
]}
```

Sau guided decoding, code kiểm tra lần hai: cột có trong profile không, role có hợp không (`measure` phải là số), `dimension` có cardinality dưới ngưỡng không. Mục sai bị bỏ và ghi log, không sửa hộ.

**Finding**:

```json
{"finding_id": "f_01", "session_id": "s_01",
 "analysis": {"type": "segment_compare", "params": {}},
 "filters": [{"col": "platform", "op": "=", "value": "android"}],
 "numbers": {"mean_segment": {"value": 182.4, "approx": true, "error": 3.1, "sample_ratio": 0.1}},
 "signal_score": 0.82,
 "chart": {"$ref": "chartspec"},
 "narrative": "...",
 "narrative_status": "verified | fallback_template",
 "provenance": {"engine": "doris", "sql_hash": "...", "rows_scanned": 10000000, "cache_hit": false}}
```

**ChartSpec** — demo tự định nghĩa một tập con tối thiểu (`type`, `title`, `x`, `y`, `series`, `data`, `annotations`) và một hàm đổi sang option Highcharts. Khi vào dự án thật, thay bằng ChartSpec của StatsCenter; ghi lại những trường demo cần mà bản thật chưa có.

**API**: `POST /profile`, `POST /analyze`, `POST /sessions`, `POST /sessions/{id}/drill`, `DELETE /sessions/{id}`; MCP server lộ ra `profile` và `analyze` dưới dạng tool.

## Lộ trình theo phase

Thứ tự bám nguyên tắc của kiến trúc: engine xong và chạy được không cần LLM trước, rồi mới đến phần agent. Ước lượng tính cho một người làm.

*Diagram: 7 phase, khoảng 21–26 ngày công; mỗi phase chỉ qua khi đạt cổng (lộ trình demo · 7 phase, 7 cổng)*

Cổng P3 là cổng cứng duy nhất không được nới: nếu còn số chưa qua number guard lọt ra thì chưa làm UI.

**P0 · Setup + contracts**

- [ ] Docker Compose: Doris FE + BE, Postgres, Redis, LiteLLM; tạo workload group `autoeda`
- [ ] LiteLLM trỏ tới Qwen local, tạo virtual key cho 2 user giả
- [ ] JSON Schema cho 5 contract, sinh Pydantic model
- [ ] Package `harness/`: LLM client, structured output + retry, tracing decorator

**P1 · Data giả + compute engine**

- [ ] Generator 5 dataset + `answers.yaml`, 3 mức scale
- [ ] Nạp Doris bằng Stream Load; ghi parquet partition theo `dt`
- [ ] Interface `Backend` với ba bản Doris, Spark, DuckDB
- [ ] SQL template cho 5 phân tích; `stats/` tính trên kết quả đã tổng hợp
- [ ] Router: EXPLAIN guard, sampling theo partition, ngưỡng chuyển sang Spark
- [ ] Test sai số so với DuckDB

**P2 · Profiler + store**

- [ ] `profile()` sinh Profile JSON v1, có `error` cho mọi số xấp xỉ
- [ ] Heuristic đoán role (time / id / measure / dimension), kiểm bằng golden
- [ ] Profile store khoá theo `dataset_ref` + partition, chỉ tính partition mới
- [ ] Ghi profile vào `context_sink`

**P3 · Planner, worker, synthesizer**

- [ ] Planner: prompt + guided decoding + validate bằng code
- [ ] 5 worker: gọi engine → LLM diễn giải → number guard → fallback template
- [ ] Synthesizer: `signal_score`, bỏ trùng, LLM viết tóm tắt
- [ ] Bật Langfuse, mỗi trace gắn user và session

**P4 · Session + API + MCP**

- [ ] Session open / drill / close; drill = chạy lại với thêm bộ lọc
- [ ] Cache Redis theo key kết quả
- [ ] REST endpoint + MCP server với tool `profile`, `analyze`

**P5 · UI**

- [ ] Màn chọn dataset + mục tiêu, danh sách finding card
- [ ] Hàm ChartSpec → option Highcharts
- [ ] Nhãn sai số, tỷ lệ sample, trạng thái narrative trên mỗi card
- [ ] Nút drill: lọc theo giá trị, tách theo cột, so sánh

**P6 · Eval gate**

- [ ] Golden plan cho 5 dataset
- [ ] Runner đo 5 tầng, ghi báo cáo, exit code khác 0 khi tụt ngưỡng
- [ ] Bộ lời giải chứa số bịa để test number guard

## Eval và kiểm tra độ đúng

`make eval` chạy đủ 5 tầng trên 5 dataset và ghi báo cáo vào `eval/reports/`. Ngưỡng dưới đây là đề xuất ban đầu; con số đo được từ demo chính là đầu vào cho quyết định 5.

| Tầng | Chỉ số | Ngưỡng đề xuất | Cách đo |
| --- | --- | --- | --- |
| Số liệu | Sai số xấp xỉ so với DuckDB tính chính xác | Distinct (HLL) ≤ 2% tương đối; quantile ≤ 2% sai số thứ hạng; số không xấp xỉ khớp 100% | pytest trong CI, scale `small` |
| Số liệu | Khoảng sai số báo cáo có đúng không | Giá trị thật nằm trong khoảng 95% ở ≥ 90% số lần | Chạy sampling lặp với nhiều seed |
| Phát hiện | Recall pattern cài sẵn trong top 10 | ≥ 80% | So với `answers.yaml` |
| Phát hiện | Finding giả trên `noise_only` | Không finding nào có điểm tín hiệu trên ngưỡng “mạnh” | Đếm trên `noise_only` |
| Planner | Tỷ lệ plan hợp lệ sau kiểm tra code | ≥ 95% mục | Log của bước validate |
| Planner | Độ trùng với golden plan | ≥ 70% | Tự viết danh sách phân tích nên chạy cho mỗi dataset |
| Diễn giải | Số chưa kiểm tra lọt lên UI | 0 — cổng cứng | Number guard + test |
| Diễn giải | Tỷ lệ rơi về template | Theo dõi, chưa đặt ngưỡng | Đếm `narrative_status` |
| Hiệu năng | Thời gian ra finding đầu tiên, thời gian drill có cache | Đo baseline, chưa đặt ngưỡng vì phụ thuộc máy | p50/p95 ở scale `medium` và `large` |

**Number guard** là cổng quan trọng nhất của demo:

1. Lấy mọi con số trong lời giải bằng regex, xử lý cả `1,234.5`, `1.234,5`, `12%`, `1,2 triệu`, `2.3M`.
2. Mỗi số phải khớp một giá trị trong `finding.numbers` sau khi làm tròn theo đúng số chữ số LLM viết. Ngày tháng và tên cột chứa số nằm trong whitelist lấy từ params.
3. Sai thì gọi lại LLM một lần, kèm danh sách số không khớp.
4. Vẫn sai thì dùng câu template sinh bằng code và đánh dấu `fallback_template`.

Nên có một bộ test riêng gồm lời giải cố ý chứa số bịa, để đo guard chặn được bao nhiêu và chặn nhầm bao nhiêu.

## Cố ý bỏ qua và rủi ro

Demo bỏ qua: Keycloak và xác thực thật, multi-tenant, canary, HA, insight generation, lớp Context thật của StatsCenter và hiệu năng cụm. Các phần này chỉ có stub hoặc interface để thay sau.

| Rủi ro trong demo | Ảnh hưởng | Cách xử lý |
| --- | --- | --- |
| Data tự sinh quá sạch | Kết quả eval đẹp hơn thật | Thêm null, giá trị bẩn, phân phối lệch; có `noise_only`; sau demo chạy thử trên 1–2 bảng thật đã làm mờ |
| Qwen local trả JSON sai hoặc chậm | Planner và worker kẹt | Guided decoding; giới hạn số worker gọi LLM cùng lúc; timeout và rơi về template |
| Doris Docker tốn RAM | Không chạy được scale lớn | Chạy `small` trước; interface `Backend` cho phép tạm bỏ Doris |
| Number guard chặn nhầm do cách viết số tiếng Việt | Nhiều finding rơi về template | Bộ test riêng cho định dạng số; ép LLM dùng một định dạng trong prompt |
| ChartSpec demo lệch với bản StatsCenter | Phải viết lại UI | Chỉ dùng tập con tối thiểu; xin schema thật sớm để đối chiếu |
| Demo phình thành sản phẩm | Trễ, không kịp chốt quyết định T02 | Giữ đúng 5 loại phân tích; UI chỉ cần đủ dùng |

Việc ngày đầu:

- [ ] Kiểm tra endpoint LLM local có hỗ trợ JSON schema / guided decoding, thử với một schema có enum
- [ ] Dựng `docker-compose.yml` với Doris, Postgres, Redis, LiteLLM; `make up` chạy xanh
- [ ] Tạo repo theo cấu trúc ở phần kiến trúc, cài `harness/` dạng editable
- [ ] Viết bản nháp JSON Schema cho `dataset_ref` và Profile JSON v1
- [ ] Viết generator cho `transactions` ở scale `small` và nạp vào Doris bằng Stream Load
