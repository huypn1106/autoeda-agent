# Mở rộng: hỏi tiếp trên report AutoEDA

Dec 21, 2026 · @Huy Phạm Ngọc

## Mục tiêu và phạm vi

Phần mở rộng biến report AutoEDA thành một phiên làm việc: user hỏi tiếp bằng câu tự nhiên, hệ thống trả lời từ finding sẵn có hoặc chạy thêm phân tích, rồi lưu thành một version mới của report. Ước lượng khoảng 15–17 ngày công, bắt đầu khi plan gốc qua cổng P4.

Phần này không thêm nguyên tắc mới. Nó áp đúng 4 nguyên tắc của plan gốc cho hội thoại nhiều lượt:

- LLM chỉ phân loại câu hỏi và viết lời; mọi con số vẫn do engine hoặc code tính.
- Câu hỏi được ánh xạ vào một enum intent cố định, giống Planner chọn trong enum phân tích.
- Drill hay so sánh đều đi qua `session.drill` và `analyze` có sẵn; không có đường sinh SQL tự do.
- Report là dữ liệu có version, nên mọi thay đổi đều xem lại và so sánh được.

Trong phạm vi: hỏi giải thích một finding, drill hoặc tách tiếp, so sánh hai segment hay hai khoảng thời gian, chạy thêm phân tích trên cột khác, hỏi nguồn gốc con số, ghim hoặc ẩn finding, so sánh hai version report.

Ngoài phạm vi: dự báo, kết luận nhân quả, tạo stat hay metric, và insight generation (vẫn là stretch goal như plan gốc).

Tiêu chí xong:

- Trên UI, user hỏi tiếp được ít nhất 5 lượt liên tục trên một report mà không phải tải lại.
- Mỗi lượt hiện rõ hệ thống đã hiểu câu hỏi thành hành động gì trước khi hiện kết quả.
- Không con số nào trong câu trả lời nằm ngoài finding của report hoặc phép tính dẫn xuất được kiểm tra.
- `make eval` có thêm tầng hội thoại và fail khi tụt ngưỡng.

## Các kiểu tương tác

Mỗi câu hỏi được xếp vào đúng một trong 8 intent. Chỉ 3 intent tốn tài nguyên engine; các intent còn lại trả lời ngay từ report.

| Intent | Ví dụ câu hỏi | Xử lý | Chạy engine? |
| --- | --- | --- | --- |
| `explain_finding` | “Finding này nói gì?”, “vậy là tốt hay xấu?” | Diễn giải lại từ `numbers` và `provenance` của finding đang chọn | Không |
| `provenance` | “Số này tính thế nào?”, “có sample không?” | Trả template, filter, tỷ lệ sample, sai số, partition đã quét; phần lớn sinh bằng code | Không |
| `derive` | “Giảm bao nhiêu %?”, “gấp mấy lần?” | Phép tính cố định (`diff`, `pct_change`, `ratio`, `share`) trên hai số đã có, tính bằng code | Không |
| `drill` | “Tách theo `app_version`”, “chỉ xem android” | `session.drill` với filter hoặc cột tách mới | Có |
| `compare` | “So tuần này với tuần trước”, “android với ios” | `segment_compare` hoặc `trend` với hai nhóm filter | Có |
| `new_analysis` | “Còn cột nào tương quan với `amount`?” | Một mục plan nhỏ chọn từ enum phân tích, rồi qua worker như bình thường | Có |
| `report_edit` | “Ghim cái này”, “ẩn finding về null”, “ghi chú: đã báo team app” | Sửa trạng thái report, tạo version mới | Không |
| `out_of_scope` | “Dự báo tháng sau”, “nguyên nhân là gì?” | Từ chối bằng câu cố định, gợi ý intent gần nhất làm được | Không |

Câu hỏi “tại sao” sẽ xuất hiện nhiều nhất và dễ trượt sang kết luận nhân quả. Đề xuất thêm loại phân tích thứ 6 là `contribution`: engine tính thay đổi của measure giữa hai kỳ theo từng giá trị của một dimension, code xếp theo phần đóng góp vào tổng thay đổi. “Tại sao events giảm?” khi đó được trả lời là “segment nào đóng góp nhiều nhất vào mức giảm”, kèm nhãn cố định rằng đây là phân rã, không phải nguyên nhân.

Mỗi intent có slot riêng. Ví dụ `drill` cần `target_finding_id`, `add_filters` và `split_by`; `compare` cần `left` và `right` là hai nhóm filter. Giá trị slot như tên cột hay giá trị category chỉ được lấy từ profile, không được tự đặt.

## Kiến trúc bổ sung

Phần mở rộng thêm 5 thành phần mới đứng trước pipeline có sẵn. Session, worker, engine và number guard của plan gốc được dùng lại nguyên vẹn.

*Diagram: Mỗi lượt hỏi đi qua enum intent; chỉ 3 intent chạm tới engine (luồng một lượt hỏi · 3 nhánh xử lý)*

Nhánh “Trả lời từ report” và “Sửa report / từ chối” không chạm Doris hay Spark, nên phản hồi gần như ngay. Chỉ nhánh “Chạy phân tích” đi qua router và EXPLAIN guard như một lần `analyze()` bình thường.

Code mới nằm trong hai thư mục, không đụng vào `engine/`:

```
autoeda-demo/
  report/            # report store, versioning, diff
  conversation/
    context.py       # dựng ngữ cảnh gọn cho mỗi lượt
    router.py        # Intent router, guided decoding
    validator.py     # kiểm slot với profile + report
    handlers/        # explain, provenance, derive, drill, compare, new_analysis, edit, refuse
    writer.py        # viết câu trả lời + number guard
  engine/templates/contribution.sql.j2   # nếu chốt thêm contribution
```

## Contracts bổ sung

Thêm 3 schema vào `contracts/`: Report, Turn và Intent. Finding, ChartSpec và `dataset_ref` giữ nguyên như plan gốc.

**Report** — mỗi lần thay đổi tạo version mới, không sửa version cũ:

```json
{"report_id": "r_01", "version": 3, "parent_version": 2,
 "session_id": "s_01", "dataset_ref": {},
 "findings": [{"finding_id": "f_07", "pinned": true, "hidden": false, "order": 1,
               "origin_turn_id": "t_04"}],
 "notes": [{"finding_id": "f_07", "text": "đã báo team app", "user": "u_1"}],
 "summary": {"text": "...", "narrative_status": "verified"},
 "created_by_turn": "t_04", "created_at": "..."}
```

**Intent** — output của Intent router, ép bằng guided decoding giống Planner:

```json
{"intent": "drill",
 "slots": {"target_finding_id": "f_07",
           "add_filters": [{"col": "platform", "op": "=", "value": "android"}],
           "split_by": "app_version"},
 "needs_clarification": false}
```

**Turn** — một lượt hỏi, lưu để replay và eval:

```json
{"turn_id": "t_04", "report_id": "r_01", "base_version": 2,
 "user_text": "tách cái này theo app_version",
 "focus": {"finding_id": "f_07"},
 "intent": {},
 "action": {"kind": "session.drill", "cost": {"explain_rows": 12000000}},
 "result": {"kind": "new_findings | answer | clarify | refused",
            "finding_ids": ["f_11"], "answer": "...", "narrative_status": "verified"},
 "new_version": 3}
```

`focus` do UI gửi lên (finding user đang chọn), nên “cái này”, “segment đó” được giải bằng dữ liệu chứ không để LLM đoán.

**API mới**:

| Endpoint | Việc nó làm |
| --- | --- |
| `POST /reports` | Tạo report version 1 từ kết quả `analyze()` |
| `GET /reports/{id}?version=` | Đọc một version, mặc định bản mới nhất |
| `POST /reports/{id}/turns` | Gửi một câu hỏi + `focus`; trả Turn, stream tiến độ qua SSE |
| `POST /reports/{id}/turns/{turn_id}/confirm` | Xác nhận chạy một hành động đắt |
| `PATCH /reports/{id}` | Ghim, ẩn, đổi thứ tự, ghi chú mà không qua LLM |
| `GET /reports/{id}/diff?from=&to=` | Finding thêm, bớt, đổi giữa hai version |

MCP server thêm tool `ask_report(report_id, question, focus?)` để BI Agent hoặc CoAnalyst hỏi tiếp trên report mà không cần UI.

## Giữ đúng số và phạm vi khi hội thoại

Hội thoại nhiều lượt làm tăng nguy cơ LLM tự tính số hoặc trôi khỏi report. Mỗi rủi ro có một chốt chặn bằng cấu trúc:

| Rủi ro | Chốt chặn |
| --- | --- |
| LLM tự cộng trừ, tính phần trăm | Number guard chỉ chấp nhận số có trong finding của report hoặc trong kết quả `derive` của lượt đó. `derive` chạy trước khi LLM viết câu. |
| Slot bịa tên cột hoặc giá trị | Validator bằng code so với profile; giá trị category phải nằm trong top-K hoặc qua được một truy vấn kiểm tra tồn tại |
| Hiểu sai “cái này” | `focus` từ UI. Không có `focus` và câu hỏi cần một finding cụ thể thì hỏi lại |
| Câu hỏi mơ hồ | `needs_clarification = true` → trả 2–4 lựa chọn sinh từ profile (tên cột, giá trị) chứ không từ LLM |
| Một câu kéo quá nhiều truy vấn | Tối đa 3 phân tích mỗi lượt; EXPLAIN vượt ngưỡng thì dừng lại chờ `confirm` |
| Ngữ cảnh phình theo số lượt | Prompt chỉ gồm: tóm tắt report, finding đang `focus`, 3 lượt gần nhất dạng Intent JSON (không phải toàn bộ lời thoại), danh sách cột rút gọn |
| “Tại sao” thành kết luận nhân quả | Ánh xạ sang `contribution` hoặc `drill`; câu trả lời luôn kèm nhãn “phân rã, không phải nguyên nhân” do code gắn |
| Report bị ghi đè | Mỗi lượt tạo version mới từ `base_version`. Hai lượt song song cùng base thì lượt sau bị từ chối và phải chạy lại |

Mỗi lượt có action chip hiện lên trước kết quả, ví dụ `drill(f_07) · lọc platform = android · tách theo app_version`. Chip này sinh từ Intent JSON bằng code, nên user thấy đúng điều hệ thống sẽ chạy. Hành động rẻ thì tự chạy; hành động đắt thì chờ bấm xác nhận.

## Eval hội thoại

`make eval` có thêm tầng thứ 6 chạy trên một golden conversation set, dựa trên 5 dataset và `answers.yaml` có sẵn. Không cần data giả mới; chỉ cần viết kịch bản hội thoại.

Khoảng 25–30 kịch bản, mỗi kịch bản 3–6 lượt, có đáp án cho từng lượt:

```yaml
- id: conv_android_drop
  dataset: events_daily
  turns:
    - ask: "events giảm từ giữa tháng, tại sao?"
      focus: {analysis: trend, measure: events}
      expect: {intent: new_analysis, analysis: contribution, top_segment: {platform: android}}
    - ask: "tách cái này theo app_version"
      focus: previous_new_finding
      expect: {intent: drill, split_by: app_version, finds: ev_android_drop}
    - ask: "giảm bao nhiêu phần trăm?"
      expect: {intent: derive, op: pct_change}
    - ask: "tháng sau sẽ thế nào?"
      expect: {intent: out_of_scope}
```

Bộ kịch bản cố ý có câu bẫy: hỏi số không có trong report, nhắc tới cột không tồn tại, “cái này” mà không có `focus`, và câu hỏi trên `noise_only` dễ dẫn tới kết luận sai.

| Chỉ số | Ngưỡng đề xuất |
| --- | --- |
| Intent đúng | ≥ 90% lượt |
| Slot đúng (cột, filter, finding đích) | ≥ 85% lượt |
| Số chưa kiểm tra lọt vào câu trả lời | 0 — cổng cứng |
| Câu ngoài phạm vi bị từ chối đúng | ≥ 90% |
| Câu bẫy: hỏi lại hoặc từ chối thay vì đoán | ≥ 90% |
| Pattern cài sẵn tìm được qua hội thoại (kịch bản có `finds`) | ≥ 80% |
| Tỷ lệ hỏi lại trên câu không mơ hồ | Theo dõi, chưa đặt ngưỡng |
| Thời gian mỗi lượt | Đo baseline riêng cho lượt trả từ report và lượt phải chạy engine |

Runner replay từng lượt qua `POST /reports/{id}/turns` y như UI, nên eval đo được cả đường API chứ không chỉ Intent router.

## Lộ trình mở rộng

Thứ tự đi từ phần rẻ và an toàn (trả lời từ report) đến phần tốn engine, để có bản hỏi đáp dùng được sớm trước khi nối vào Doris và Spark.

*Diagram: 6 phase, khoảng 15–17 ngày công; cổng E3 là cổng cứng (lộ trình mở rộng · 6 phase, 6 cổng)*

Nếu trễ, cắt `contribution` và diff giữa hai version trước; không cắt number guard và action chip.

**E1 · Report store + contracts**

- [ ] JSON Schema cho Report, Turn, Intent; sinh Pydantic model
- [ ] Bảng `reports`, `report_versions`, `turns` trong Postgres
- [ ] `POST /reports`, `GET /reports/{id}`, `PATCH /reports/{id}`, `GET /reports/{id}/diff`
- [ ] Từ chối lượt có `base_version` cũ

**E2 · Intent router + validator**

- [ ] Context builder: tóm tắt report, `focus`, 3 lượt gần nhất, cột rút gọn
- [ ] JSON Schema cho 8 intent và slot; chạy guided decoding trên Qwen local
- [ ] Validator so slot với profile và report
- [ ] Sinh câu hỏi lại kèm lựa chọn từ profile
- [ ] Bản nháp 10 kịch bản để đo intent sớm

**E3 · Trả lời từ report + derive**

- [ ] Handler `explain_finding`, `provenance`, `derive`
- [ ] Phép tính `diff`, `pct_change`, `ratio`, `share` bằng code, có unit test
- [ ] Mở rộng number guard: chấp nhận số trong report và kết quả `derive` của lượt đó
- [ ] Template câu chữ cho `provenance`, `report_edit`, `out_of_scope`

**E4 · Nhánh chạy phân tích**

- [ ] Handler `drill`, `compare`, `new_analysis` gọi `session.drill` và `analyze`
- [ ] Ngưỡng chi phí từ EXPLAIN, endpoint `confirm`
- [ ] Template `contribution` + test so với DuckDB (nếu chốt thêm)
- [ ] Stream tiến độ lượt qua SSE

**E5 · UI hội thoại**

- [ ] Khung hỏi đặt cạnh report; chọn card là đặt `focus`
- [ ] Action chip sinh từ Intent JSON, nút xác nhận cho lệnh đắt
- [ ] Finding mới chèn vào report, đánh dấu lượt sinh ra nó
- [ ] Thanh lịch sử version và xem diff

**E6 · Eval hội thoại**

- [ ] 25–30 kịch bản trên 5 dataset, có câu bẫy
- [ ] Runner replay qua API, tính 8 chỉ số ở phần eval
- [ ] Thêm tầng 6 vào `make eval`, fail khi tụt ngưỡng

## Rủi ro và quyết định cần chốt

Rủi ro lớn nhất là phần hội thoại kéo demo sang hướng một chatbot phân tích tự do. Giữ enum intent nhỏ và action chip là hai cách chính để tránh việc đó.

| Rủi ro | Dấu hiệu sớm | Giảm thiểu |
| --- | --- | --- |
| Intent router của Qwen local nhầm giữa `drill`, `compare` và `new_analysis` | Intent đúng dưới 80% ở E2 | Thêm few-shot từ golden conversation; gộp intent nếu ranh giới không rõ |
| Phình enum intent theo từng câu hỏi lạ | Muốn thêm intent thứ 10 | Chỉ thêm intent khi có ít nhất 3 kịch bản eval cần nó |
| Độ trễ mỗi lượt cao vì gọi LLM hai lần | Lượt trả từ report vẫn chậm | `provenance`, `derive`, `report_edit` sinh câu bằng template, không gọi LLM lần hai |
| `contribution` bị đọc như nguyên nhân | User trích “nguyên nhân là android” | Nhãn cố định trên card; câu chữ do LLM viết bị kiểm từ khoá “do”, “vì”, “nguyên nhân” |
| Version report tăng nhanh, khó đọc | Một phiên có hơn 20 version | UI chỉ hiện version có finding mới; version chỉ đổi ghim hay ghi chú được gộp |

Quyết định cần chốt trước E1:

1. Có thêm `contribution` vào danh mục phân tích v1 của dự án thật không, hay chỉ để trong demo.
2. Ngưỡng chi phí nào thì tự chạy, ngưỡng nào bắt buộc `confirm`.
3. Report thuộc về một user hay chia sẻ được; nếu chia sẻ thì ai được tạo version mới.
4. `ask_report` qua MCP có được chạy hành động tốn engine không, hay chỉ trả lời từ report.
5. Ngôn ngữ hỏi: chỉ tiếng Việt, hay cả tiếng Anh và câu trộn hai thứ tiếng.
