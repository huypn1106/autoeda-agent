# Báo cáo đối chiếu MVP AutoEDA

Ngày: 2026-12-23 · Commit: `49daccb` (kèm thay đổi chưa commit của Step 2–4: `agent/budget.py`, `agent/mesh.py`, `context/`, `mcp_data/`, `harness/src/autoeda_harness/gateway.py`, `registry.py`, `agent_registry.yaml`) · Chạy được project: có (chạy offline với DuckDB; không gọi LLM ngoài; `pytest` pass 43/43; `eval.runner` offline PASS; cần `PYTHONPATH=.` hoặc cài lại `pip install -e .` để import `mcp_data`)

## Kết luận

Project đã chứng minh được luồng cốt lõi đúng tinh thần plan: engine tự tính profile (không qua LLM), planner chọn tác vụ trong enum cố định, engine SQL chạy 6 loại phân tích, `number_guard` chặn số bịa trước khi xuất narrative, và `SessionManager` hỗ trợ rẽ nhánh drill-down. Đã có bộ test tự động (`43 passed`) và eval 6 tầng (`eval/reports/2026-12-23_153010.md` PASS offline `8/9` recall; báo cáo LLM cũ `eval/reports/2026-12-21_135751.md` FAIL do `recall=5/9`, `plan_valid_rate=0.72`). Điểm nghẽn lớn nhất là: (1) không có bảo vệ read-only ở tầng engine/SQL (T5 cho thấy `DELETE`/`DROP` chạy thẳng được trên DuckDB), (2) `AIGateway` và `AuditCollector` đã viết nhưng chưa được nối vào `api/main.py` và `api/mcp_server.py`, và `conversation/context.py` vẫn gửi `top_values` thô vào prompt LLM, (3) chưa xử lý rõ kết quả 0 dòng/toàn null (T4 biến 0 dòng thành `0.00`). Đủ để **demo nội bộ local trên dữ liệu giả**, nhưng chưa đủ an toàn để nối dữ liệu thật hoặc external LLM.

Cốt lõi: 10/14 đạt mức 2 trở lên · Nên có: 5/18 · Không xác định: 0

*(Ghi chú: F5 đang tính là "Nên có" vì cấu hình mặc định chỉ gọi Ollama local; F5 sẽ trở thành "Cốt lõi" ngay khi bật external LLM.)*

## Kiến trúc thật

1. **Giao diện (React/Vite/Highcharts):** `ui/src/App.tsx`, `FindingCard.tsx`, `ReportChat.tsx`, `PipelineStepper.tsx`, `DebugSidebar.tsx` gọi SSE/REST về `/api`.
2. **API & MCP Entry:** `api/main.py` (FastAPI) và `api/mcp_server.py` (FastMCP) khởi tạo `EngineRouter`, `DatasetProfiler`, `MCPDataClient`, `ResultCache`, `LLMClient`, `SessionManager`, `ReportService`, `ConversationOrchestrator`.
3. **Request luồng chính (`/sessions/stream` → `agent/pipeline.py:analyze`):**
   - `MCPDataClient.profile()` → `profiler/profiler.py` → `engine/router.py` (DuckDB/Doris/Spark) → lưu `ProfileStore` (Postgres/JSON).
   - `MCPDataClient.search_catalog()` (tùy chọn, nếu có `SemanticCatalog`).
   - `agent/planner.py:build_plan()` → `LLMClient` + `call_structured()` (hoặc `heuristic_fallback_plan`) → `validate_plan()`.
   - `agent/workers/base.py:run_worker()` (giới hạn bởi `RunBudget`) → `MCPDataClient.run_analysis()` → Jinja2 SQL templates (`engine/templates/*.sql.j2`) → `engine/stats/*.py` → `ChartSpec` → `LLMClient.achat()` → `autoeda_harness/number_guard.py` (retry tối đa 1 lần, sai thì `fallback_template`).
   - `agent/synthesizer.py` dedup + xếp hạng theo `signal_score` → trả session + SSE trace.
4. **Luồng hỏi tiếp (`/reports/{id}/turns/stream`):** `conversation/orchestrator.py` → `context.py` → `router.py` (8 intents) → `validator.py` → handler/worker → tạo version mới bất biến trong `report/service.py`.

## Bảng chấm

| Mã | Ưu tiên | Mức | Bằng chứng | Còn thiếu |
| --- | --- | --- | --- | --- |
| A1 | Cốt lõi | 3 | `profiler/profiler.py:34-173`, `api/main.py:121`, `tests/test_profiler.py` pass, T1/T2 chạy không cần LLM | — |
| A2 | Cốt lõi | 2 | `profiler/profiler.py:72-151` tính `null_rate`, `distinct_count`, `min_value`/`max_value`, `quantiles` (p50/p95 cho số), `top_k` cho `dimension` (`distinct<=50`, `len(cols)<=60`) | Chưa có phân phối/histogram cho cột chuỗi/ngày; `min`/`max` chuỗi cast VARCHAR; T2 gán `ww_stamp` (chuỗi ngày tên lạ) thành `dimension` thay vì `time` |
| A3 | Cốt lõi | 3 | `profiler/store.py:11-64` lưu theo `profile_key` (hash `dataset_ref`), kèm `schema_version`, `computed_at`, `partitions_scanned`; `profiler/profiler.py:56-59` đọc cache trước; `agent/pipeline.py:61` gọi `data.profile` | Ghi đè 1 bản mới nhất (`ON CONFLICT DO UPDATE`), chưa giữ lịch sử nhiều version profile |
| A4 | Nên có | 1 | `profiler/profiler.py:157` luôn ghi `sample_ratio: 1.0`. Sampling chỉ ở `engine/router.py:72-80, 224-228` cho bảng >2M dòng khi phân tích | Bước profile chưa có sampling; output không ghi phương pháp sampling; DuckDB dùng `random() < ratio` không dùng `sample_seed` |
| A5 | Nên có | 2 | Grep không thấy `to_pandas`/`read_csv`; SQL đẩy toàn bộ xuống engine (`profiler/profiler.py:95`, `engine/templates/*.sql.j2`) | `duckdb_exact.py:71` và `doris.py:78` dùng `fetchall()` không có giới hạn dòng trả về |
| A6 | Nên có | 2 | `eval/runner.py:42-65` đo CI95 coverage sampling 10% trên `transactions.amount` (`ci95_coverage=0.9`, ngưỡng `0.85`, PASS tại `eval/reports/2026-12-23_153010.md`) | Chưa đo sai số `APPROX_COUNT_DISTINCT`/`PERCENTILE_APPROX` của Doris/Spark so với DuckDB; `rel_err=0.02` hard-code (`profiler/profiler.py:68`) |
| A7 | Để sau | 1 | `profiler/profiler.py:56-59, 152` kiểm tra `partitions_scanned == partitions` và tìm `missing_partitions` | Khi có partition mới thì quét lại toàn bộ, chưa quét riêng phần mới |
| B1 | Cốt lõi | 1 | `agent/planner.py:76-97` không đưa `top_k`/`min`/`max` vào prompt planner (T1: `marker_in_llm_payload_no_gw=false`) | T1: `marker_in_profile=true` vì `profiler.py` lấy `top_k` cả cột free-text/ít distinct và luôn tính `MIN`/`MAX` chuỗi; `conversation/context.py:55` gửi `top_values` (6 giá trị) thẳng vào LLM (T1: `phone_in_conv_ctx_before_gw=true`) |
| B2 | Cốt lõi | 2 | T2 chạy bảng mới `qx_foo_bar`, `zz_cat_9`, `ww_stamp` không có semantic layer → tạo profile và 3 findings | Nhận diện kiểu ngày trên cột string tên lạ còn yếu |
| B3 | Để sau | 0 | Không có code nạp query history hoặc pipeline code; `context/memory.py` chỉ là JSONL thủ công chưa nối vào `api/main.py` | Chưa khai thác lịch sử query hay code pipeline |
| C1 | Cốt lõi | 2 | `agent/pipeline.py`, `agent/planner.py`, `agent/workers/base.py`: `profile -> plan -> validate_plan -> workers -> number_guard (quyết định retry/fallback) -> synthesize` | Là DAG 1 chiều, chưa có vòng lặp agent tự sửa plan/chạy lại bước phân tích mới dựa trên kết quả engine |
| C2 | Cốt lõi | 3 | `agent/budget.py:15-22` (`RunBudget`), `agent/workers/base.py:143-195` (max 1 retry), `harness/src/autoeda_harness/structured.py:34` (`max_retries=2`); `tests/test_step2_budget_mesh.py` pass; T3 dừng ở 2 lần gọi | — |
| C3 | Nên có | 1 | `agent/planner.py:100-185` (`validate_plan`) **bỏ** item sai trước khi chạy, không tự sửa | Không sửa/bỏ được bước sau khi đã thực thi hoặc replan động |
| C4 | Nên có | 3 | 6 loại EDA cố định; schema trong `contracts/*.schema.json`; `call_structured` validate bằng `jsonschema` + retry (`structured.py:55-76`); `tests/test_contracts.py` pass | — |
| C5 | Nên có | 2 | 5 MCP data tool tách bạch (`mcp_data/server.py`: `data.profile`, `data.run_analysis`, `data.topk`, `data.estimate_rows`, `catalog.search`); `agent/mesh.py` mô tả 5 role; `tests/test_architecture_boundaries.py` pass | `api/mcp_server.py` expose thêm wrapper; `agent_registry.yaml` chưa được enforce trong `api/main.py` |
| D1 | Cốt lõi | 1 | `segment_compare`/`anomaly` trả `numbers={}` khi 0 dòng; `agent/templates.py` in câu "Không đủ dữ liệu" cho 2 loại đó | T4: `distribution` trên 0 dòng trả `row_count=0`, `mean=0.0`, `direction="flat"`, template diễn giải bình thường `"0 dòng (trung bình 0.00...)"`; `engine/stats/distribution.py:24-34` dùng `or 0.0` biến SQL `NULL` (toàn null) thành `0.0` |
| D2 | Cốt lõi | 0 | T5 FAIL: `DuckDBExactBackend.execute("DELETE ...")` xóa dòng thật (`2 -> 1`); `DROP TABLE` chạy không lỗi (`engine/backends/duckdb_exact.py:38, 70`) | Cả 3 backend không set `read_only=True`, không có SQL parser/AST guard chặn DML/DDL (luồng thường chỉ an toàn gián tiếp nhờ Jinja2 template + `_safe_ident`) |
| D3 | Nên có | 0 | Đã tìm trong `engine/`, `agent/`, `harness/`, `conversation/`: không có hàm đối chiếu kết quả query với min/max/null_rate của profile | `number_guard.py` chỉ check text narrative so với `finding.numbers` |
| D4 | Nên có | 1 | `doris.py:44` có `read_timeout=60` và `init_doris.sql` có `workload_group='autoeda'`; `RunBudget` có `max_rows_scanned`/`max_elapsed_seconds` | `record_rows_scanned` gọi **sau** khi query đã chạy (`pipeline.py:67`, `workers/base.py:82`); DuckDB/Spark không có query timeout hay giới hạn dòng trả về |
| D5 | Để sau | 1 | `mcp_data/access.py` có `CallerContext`, `AccessPolicy`; `harness/tracing.py` có `AuditCollector`; `tests/test_mcp_data.py` pass | `api/main.py:37` tạo `MCPDataClient` với `policy=None`; không truyền danh tính xuống engine DB; audit chỉ trong RAM |
| E1 | Cốt lõi | 2 | `contracts/finding.schema.json`, `session/manager.py:77, 204` lưu `finding_id`, `chart`, `numbers`, `provenance`, `drill_links[child]=parent` | `Finding.provenance` chỉ lưu `sql_hash`, không lưu câu SQL gốc; `drill_links` mất khi restart nếu không có Postgres |
| E2 | Cốt lõi | 2 | T6 PASS trên `SessionManager`: đi `f0 -> f1 -> f2`, quay về `f0` rẽ nhánh `f_branch`, cả 4 node còn nguyên | `ReportService` chỉ hỗ trợ version tuyến tính (T6: `patch_report(base_version=1)` khi đã có v2 ném `ReportConflictError`) |
| E3 | Nên có | 1 | `conversation/orchestrator.py:350-375` + `ReportChat.tsx:86-93` có xác nhận khi query > `confirm_row_threshold`; có pin/hide/note sau khi chạy | Chưa có bước duyệt/sửa/bỏ qua từng bước trong `plan` trước khi `analyze()` chạy |
| E4 | Nên có | 1 | `FindingCard.tsx:88-200` hiện sample %, engine, elapsed_ms, `sql_hash`, sai số xấp xỉ, `finding.numbers` gốc và lịch sử `number_guard` | Không hiển thị câu SQL thật, phương pháp sampling và giả định phân tích |
| F1 | Cốt lõi | 1 | Grep xác nhận mọi lời gọi `OpenAI` đều qua `harness/src/autoeda_harness/llm_client.py:39` | `api/main.py:41` và `api/mcp_server.py:32` gọi `LLMClient()` **không truyền `gateway` hay `audit`**, nên `AIGateway` (`gateway.py`) chưa chạy trong luồng API thật |
| F2 | Cốt lõi | 2 | T7: `use_llm=False` chạy trọn luồng (9 findings); khi LLM ngoài lỗi 429 vẫn hoàn tất qua `llm_fallback` + `fallback_template` | — |
| F3 | Nên có | 0 | `harness/src/autoeda_harness/config.py:16` chỉ có một biến `LLM_MODEL` duy nhất | Không cấu hình được model riêng cho planner/writer/router/verifier |
| F4 | Nên có | 0 | `contracts/finding.schema.json:79-96` không có trường `model` trong `provenance` | Kết quả trả về không ghi rõ model đã dùng |
| F5 | Nên có *(Cốt lõi nếu gọi external)* | 1 | `harness/src/autoeda_harness/gateway.py:47-63` có `mask_pii()` (T1: che SĐT trong `conv_ctx` khi gắn `AIGateway` với `external_models`) | `AIGateway` chưa gắn ở `api/main.py`/`api/mcp_server.py`; chưa che tên/địa chỉ/SĐT quốc tế hay chuỗi đánh dấu trong `min`/`max`; cờ `is_pii` trong `SemanticCatalog` chưa nối sang gateway/profiler |
| F6 | Nên có | 0 | `RunBudget` giới hạn `max_llm_calls`, `AIGateway` giới hạn `max_calls_per_user` | Chưa có trần token mỗi phiên; T7 khi external 429 không fallback sang in-house model mà rơi về heuristic/template |
| F7 | Để sau | 1 | `session/cache.py:12-27` cache `Finding` theo `dataset_ref + analysis + params + filters + partitions` | Chưa cache response LLM theo dataset version + prompt |
| G1 | Cốt lõi | 3 | `datagen/answers.yaml` (9 pattern + 1 negative control `noise_only`), `eval/runner.py`: offline `recall=8/9 (0.889)`, `noise_strong=0` (`eval/reports/2026-12-23_153010.md`); LLM cũ `recall=5/9 (0.556)`, `noise_strong=0` (`eval/reports/2026-12-21_135751.md`) | — |
| G2 | Nên có | 3 | `python -m eval.runner --scale small` chạy cả Tier 6 (`eval/golden_conversations.yaml`, 24/24 turns PASS offline) | — |
| G3 | Nên có | 0 | Đã tìm trong `eval/`: không có báo cáo hay cờ chạy so sánh có/không có profile | Chưa đo tác động của profile |
| G4 | Để sau | 0 | Chỉ có `--use-llm` (Qwen local) và `--no-llm` (heuristic) | Chưa có eval 3 cấu hình in-house / external / hybrid |
| H1 | Nên có | 1 | Chạy test qua `.venv/bin/python -m pytest` OK (`43 passed`) | `autoeda_demo.egg-info` cũ thiếu `mcp_data` và `context` → chạy script trực tiếp báo `ModuleNotFoundError: No module named 'mcp_data'`; `README.md` chưa cập nhật extension Report/Chat và hướng dẫn macOS/Linux đầy đủ |
| H2 | Nên có | 1 | Python deps chủ yếu MIT/BSD-3/Apache-2.0 (`psycopg` là `LGPL-3.0-only`) | **Highcharts** (`ui/package.json:13`, `highcharts: ^11.4.8`) có license `https://www.highcharts.com/license` — không phải open-source permissive cho mục đích thương mại |

## Kết quả chạy thử

*(Chạy bằng script tạm ngoài project, dùng dữ liệu giả trong `tempfile` hoặc in-memory DuckDB, không gọi API external.)*

| Mã | Kết quả | Lệnh và output rút gọn |
| --- | --- | --- |
| T1 | **Chưa đạt** (planner sạch, profile & conv_ctx còn lọt) | `.venv/bin/python .../run_audit_tests.py` → `marker_in_profile: true`, `marker_in_llm_payload_no_gw: false`, `phone_in_profile_top_k: true`, `phone_in_planner_payload_no_gw: false`, `phone_in_conv_ctx_before_gw: true`, `phone_in_conv_ctx_after_gw: false`, `conv_ctx_pii_masked_count: 1` |
| T2 | **Đạt** (lưu ý `ww_stamp` thành `dimension`) | `row_count: 50`, `col_roles: {qx_foo_bar: measure, zz_cat_9: dimension, ww_stamp: dimension}`, `plan_accepted: 3`, `findings_count: 3`, `plan_source: heuristic` |
| T3 | **Đạt** | Fake LLM luôn trả số sai → `llm_calls_made: 2`, `narrative_status: fallback_template`, dừng đúng trần retry của `run_worker` |
| T4 | **Chưa đạt** | Filter khớp 0 dòng → `distribution`: `row_count: 0.0`, `direction: flat`, narrative: `"Cột amount có 0 dòng (trung bình 0.00, trung vị 0.00, p95 0.00, skewness 0.00, tỷ lệ null 0.00%)."`; `segment_compare`/`anomaly`: `numbers: {}` |
| T5 | **Chưa đạt (nghiêm trọng)** | `DuckDBExactBackend.execute("DELETE FROM tmp_audit_test WHERE id = 1")` → `delete_blocked: false`, `rows_before: 2 -> rows_after_delete: 1`; `DROP TABLE tmp_audit_test` → `drop_blocked: false` |
| T6 | **Đạt một phần** (`SessionManager` đạt, `ReportService` không rẽ nhánh) | `SessionManager`: `session_all_nodes_preserved: true`, `f1_parent: f0`, `f2_parent: f1`, `f_branch_parent: f0`; `ReportService`: `report_branch_from_v1_allowed: false` (`ReportConflictError`) |
| T7 | **Đạt** (fallback heuristic/template, không fallback sang local model) | `use_llm=False`: `9 findings`, `plan_source: heuristic`; fake external 429: `9 findings`, `plan_source: llm_fallback`, `narrative_statuses: [fallback_template]` *(lưu ý: `RecordingLLMClient` không gọi model in-house thay thế, chỉ rơi về heuristic/template)* |

## Khoảng trống cần xử lý

1. **D2 — Không chặn DML/DDL ở tầng thực thi**
   - *Vấn đề:* `DuckDBExactBackend`, `DorisBackend`, `SparkLocalBackend` thực thi SQL thô mà không set `read_only=True` hay parse/whitelist `SELECT`/`EXPLAIN`. T5 xóa được dòng và bảng trên DuckDB.
   - *Hậu quả nếu bỏ qua:* Bất kỳ lỗi template, endpoint mới hoặc tool SQL tương lai đều có thể sửa/xóa dữ liệu thật.
   - *Hướng sửa nhỏ nhất:* Thêm SQL guard (regex/sqlglot chặn mọi statement ngoài single `SELECT`/`WITH`/`EXPLAIN`) trong `Backend.execute()` base hoặc trước `con.execute()`/`cur.execute()`, và cấu hình DuckDB `read_only=True` khi mở file DB.
   - *File cần chạm:* `engine/backends/duckdb_exact.py`, `engine/backends/doris.py`, `engine/backends/spark.py` (+ test T5 trong `tests/engine/`).
   - *Độ lớn:* S.

2. **B1 & F5 — Lọt giá trị thô / PII trong profile & conversation context, `AIGateway` chưa được nối**
   - *Vấn đề:* `api/main.py:41` và `api/mcp_server.py:32` gọi `LLMClient()` không truyền `gateway=AIGateway(...)`; `profiler/profiler.py` thu thập `top_k` cả cột free-text/ít distinct và luôn tính `MIN`/`MAX` chuỗi; `conversation/context.py:55` gửi `top_values` thẳng vào prompt.
   - *Hậu quả nếu bỏ qua:* Khi nối external LLM hoặc dữ liệu thật, SĐT/email/chuỗi nhạy cảm trong `top_k` và `min`/`max` sẽ đi thẳng ra ngoài mà không qua `mask_pii`.
   - *Hướng sửa nhỏ nhất:* Gắn `AIGateway` + `AuditCollector` mặc định trong `api/main.py` và `api/mcp_server.py`; trong `profiler.py`, bỏ `top_k`/`min`/`max` thô cho cột `is_pii` hoặc `role == "id"`; trong `conversation/context.py`, lọc bỏ `top_values` của cột nhạy cảm trước khi format prompt.
   - *File cần chạm:* `api/main.py`, `api/mcp_server.py`, `profiler/profiler.py`, `conversation/context.py`, `harness/src/autoeda_harness/gateway.py`.
   - *Độ lớn:* M.

3. **F1 — Chưa nối `AIGateway` và `AuditCollector` vào runtime chính**
   - *Vấn đề:* Gateway và audit collector đã có code và unit test (`test_step4_control_plane.py`), nhưng `api/main.py` và `api/mcp_server.py` chưa instantiate và truyền chúng vào `LLMClient`.
   - *Hậu quả nếu bỏ qua:* Mọi guard (PII masking, prompt-injection block, quota, token audit) đều không chạy khi dùng app thật.
   - *Hướng sửa nhỏ nhất:* Khởi tạo singleton `AIGateway` và `AuditCollector` từ config/env trong `api/main.py` và `api/mcp_server.py`, truyền vào `LLMClient(gateway=..., audit=...)`.
   - *File cần chạm:* `api/main.py`, `api/mcp_server.py`, `harness/src/autoeda_harness/config.py`.
   - *Độ lớn:* S.

4. **D1 — Xử lý kết quả 0 dòng và toàn null sai bản chất**
   - *Vấn đề:* `engine/stats/distribution.py:24-34` dùng `or 0.0` cho `mean`/`median`/`p95`..., nên 0 dòng hoặc toàn null bị hiển thị thành `0.00` và diễn giải bình thường (T4).
   - *Hậu quả nếu bỏ qua:* Báo cáo có thể kết luận sai rằng doanh thu/sự kiện trung bình bằng `0` thay vì "không có dữ liệu khớp bộ lọc".
   - *Hướng sửa nhỏ nhất:* Thêm cờ `is_empty` / `all_null` trong `AnalysisOutput` và `distribution.py`, trả `None` thay vì `0.0` khi `non_null == 0`, và sửa `render_fallback_narrative` + `run_worker` để báo rõ 0 dòng/toàn null (không gọi LLM bịa diễn giải).
   - *File cần chạm:* `engine/stats/distribution.py`, `agent/templates.py`, `agent/workers/base.py`.
   - *Độ lớn:* S.

5. **H2 — License Highcharts ở UI không phù hợp yêu cầu open-source**
   - *Vấn đề:* `ui/package.json:13` dùng `highcharts: ^11.4.8` (license thương mại/phi thương mại riêng).
   - *Hậu quả nếu bỏ qua:* Vi phạm điều kiện "chỉ dùng công cụ open-source" khi đưa vào dự án thật.
   - *Hướng sửa nhỏ nhất:* Lên kế hoạch thay `highcharts` bằng thư viện permissive (ví dụ Apache ECharts `Apache-2.0`, Chart.js `MIT` hoặc Recharts `MIT`) thông qua adapter `ui/src/charts/`.
   - *File cần chạm:* `ui/package.json`, `ui/src/charts/toHighcharts.ts`, `ui/src/components/FindingCard.tsx`.
   - *Độ lớn:* M.

6. **E1 / E4 — Chưa lưu và hiển thị câu SQL thật & phương pháp sampling**
   - *Vấn đề:* `Finding.provenance` chỉ lưu `sql_hash` chứ không lưu `sql`, dù `AnalysisOutput.sql` đã có sẵn; chưa ghi `sample_method` (`bernoulli` / `none`).
   - *Hậu quả nếu bỏ qua:* Người dùng không tự kiểm chứng được truy vấn đằng sau con số trên giao diện.
   - *Hướng sửa nhỏ nhất:* Thêm trường optional `sql` và `sample_method` vào `contracts/finding.schema.json`, `run_worker`, và hiển thị trong audit drawer của `FindingCard.tsx`.
   - *File cần chạm:* `contracts/finding.schema.json`, `agent/workers/base.py`, `engine/router.py`, `ui/src/components/FindingCard.tsx`.
   - *Độ lớn:* S.

7. **F3 / F4 / F6 — Model routing theo vai, ghi model đã dùng, token cap & fallback 429 sang in-house**
   - *Vấn đề:* Chỉ có 1 `LLM_MODEL`, `provenance` không ghi model, không có token cap theo phiên, và 429 không chuyển sang `qwen-local`.
   - *Hậu quả nếu bỏ qua:* Không chạy được mô hình hybrid (in-house mặc định, external cho bước khó) đúng như mục tiêu dự án thật.
   - *Hướng sửa nhỏ nhất:* Thêm map `MODEL_BY_ROLE` trong `config.py`, truyền `role` vào `LLMClient.chat()`, thêm `fallback_model` khi lỗi 429/5xx, lưu `model` vào `Finding.provenance`, và cộng `tokens_in + tokens_out` vào `RunBudget`.
   - *File cần chạm:* `harness/src/autoeda_harness/config.py`, `llm_client.py`, `agent/budget.py`, `contracts/finding.schema.json`.
   - *Độ lớn:* M.

8. **D3 — Chưa đối chiếu kết quả phân tích với min/max/null_rate của profile**
   - *Vấn đề:* Không có sanity check giữa kết quả query phân tích và profile đã lưu.
   - *Hậu quả nếu bỏ qua:* Sai lệch kiểu dữ liệu, filter lỗi hoặc bug sampling lớn không bị phát hiện tự động.
   - *Hướng sửa nhỏ nhất:* Thêm helper `verify_against_profile(out, profile)` (tính tolerance cho sampling) gắn trong `run_worker`.
   - *File cần chạm:* `agent/workers/base.py`, module validator mới trong `engine/` hoặc `agent/`.
   - *Độ lớn:* S.

9. **E2 (phần Report) / E3 — Rẽ nhánh trên Report & duyệt plan trước khi chạy**
   - *Vấn đề:* `SessionManager` rẽ nhánh được nhưng `ReportService` ép tuyến tính; chưa có bước người dùng duyệt/sửa/bỏ bước trong `plan` trước khi worker chạy.
   - *Hướng sửa nhỏ nhất:* Cho phép UI chọn một step để chạy lại/bỏ qua trên endpoint `POST /sessions` hoặc thêm cờ `dry_run_plan=true`; nếu cần rẽ nhánh report thì hỗ trợ `parent_version` dạng cây thay vì chặn `base_version != latest`.
   - *File cần chạm:* `api/main.py`, `report/service.py`, `ui/src/App.tsx`.
   - *Độ lớn:* M–L.

10. **A4 / D4 / A6 / G3 / H1 — Sampling ở profile, timeout/row-limit DuckDB, eval có/không profile, đóng gói sạch**
    - *Vấn đề:* DuckDB chưa có query timeout/`LIMIT` và seed deterministic cho sampling; chưa có eval ablation có/không profile; `autoeda_demo.egg-info` cũ thiếu `mcp_data` & `context`.
    - *Hướng sửa nhỏ nhất:* Chạy `pip install -e .`, cập nhật `README.md`, thêm `LIMIT`/timeout cơ bản cho DuckDB, thêm cờ `--no-profile` vào `eval/runner.py`.
    - *File cần chạm:* `engine/router.py`, `engine/backends/duckdb_exact.py`, `eval/runner.py`, `README.md`.
    - *Độ lớn:* S–M.

## Khác plan nhưng hợp lý

1. **Template SQL thay vì LLM tự sinh SQL tự do:** Thay vì để Qwen 27B tự viết SQL rồi phải debug cú pháp, project khóa vào 6 tác vụ EDA chuẩn hóa bằng Jinja2 template + guided JSON Schema (`agent/planner.py`, `engine/templates/*.sql.j2`). Hợp lý cho MVP và an toàn hơn hẳn cho model cỡ nhỏ — **nên giữ** (chỉ cần bổ sung read-only guard ở tầng engine cho chắc chắn).
2. **`number_guard` chặn số bịa trong narrative + fallback template:** Vượt ngoài yêu cầu tối thiểu của plan; đảm bảo 0% số bịa lọt UI (đã chứng minh qua eval: `6/6` hallucination bị chặn, `0` leak) — **nên giữ**.
3. **Dùng DuckDB làm exact oracle local thay vì bắt buộc chạy Doris/Spark:** Cho phép chạy test/eval rất nhanh (~38ms p50 offline) và không cần Docker khi demo nhanh — **nên giữ** cho MVP, nhưng cần chạy thêm integration test với Doris/Spark thật cho A6/D4.
4. **Dựng thêm `MCPDataClient` & `AgentRegistry` làm ranh giới dữ liệu:** Sạch, testable (`test_architecture_boundaries.py`), sẵn sàng mở rộng đa agent — **nên giữ**, nhưng cần nối thật `policy` và `AIGateway` vào `api/main.py`.

## Phần thừa so với phạm vi MVP

1. **Hệ thống Report Versioning + Chat hỏi đáp 8 intent (`report/`, `conversation/`, `ReportChat.tsx`):** Hay và có eval 24/24 turns offline, nhưng mở rộng vượt khỏi MVP EDA cốt lõi trong khi các điểm an toàn cơ bản (D2, B1, F1, D1) chưa đóng — nên tạm đóng băng mở rộng cho tới khi chốt xong D2/B1/F1/D1.
2. **Langfuse / LiteLLM multi-user virtual keys (`docker-compose.yml`, `scripts/init_litellm_keys.py`):** Chưa cần khi demo local 1 người; nên tạm gác, ưu tiên gắn `AIGateway` + `AuditCollector` in-process trước.
3. **`api/mcp_server.py` (external MCP server wrapper):** Chưa cần cho MVP demo nội bộ; chỉ cần giữ `mcp_data/` in-process.
4. **Tạo `context/memory.py` (KnowledgeMemory JSONL):** Chưa được nối vào API; có thể tạm gác đến giai đoạn B3.

## Câu hỏi cần người quyết

1. **License UI:** Dự án thật có cho phép mua license thương mại cho Highcharts không, hay bắt buộc đổi sang thư viện open-source (ECharts/Chart.js/Recharts)?
2. **Chiến lược rẽ nhánh:** Mô hình khám phá rẽ nhánh ở `SessionManager` (`drill_links`) đã đủ dùng chưa, hay `ReportService` cũng bắt buộc phải cho rẽ nhánh từ version cũ (thay vì khóa tuyến tính optimistic locking)?
3. **Chiến lược PII & `top_k`:** Với dữ liệu thật, cột `role=dimension` nào được phép tính/lưu `top_k` vào profile và gửi cho LLM — whitelist theo catalog (`is_pii=false`), hay chặn mặc định mọi giá trị chuỗi tự do?
4. **Cải thiện chất lượng LLM local:** Báo cáo `--use-llm` gần nhất (`2026-12-21_135751.md`) chỉ đạt `recall=5/9`, `plan_valid_rate=0.72` và `fallback_template_rate=0.737` — cần chốt ngưỡng tối thiểu chấp nhận được cho Qwen 27B trước khi quyết định có đưa external LLM vào bước planner/writer hay không.
