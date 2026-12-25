# Đối chiếu MVP AutoEDA với plan

Bạn là kỹ sư review. Hãy đối chiếu project trong thư mục hiện tại với plan bên dưới, rồi viết báo cáo cho biết project đã đạt đến đâu, thiếu gì và nên làm gì tiếp.

Chỉ đánh giá, không sửa code của project.

## 1. Bối cảnh

AutoEDA là công cụ tự động khám phá dữ liệu (EDA) và cho người dùng khám phá tương tác trên kết quả đó.

- **Phạm vi chính:** EDA và EDA tương tác. Tự động sinh insight là phần mở rộng, thiếu thì không trừ điểm.
- **MVP:** chạy local, dữ liệu giả tự sinh, mục đích là thử luồng trước khi làm dự án thật.
- **Dự án thật:** dữ liệu rất lớn, chỉ dùng công cụ open-source.
- **Model:** mở cho hai hướng, in-house (Qwen cỡ 27B) và external có giới hạn sử dụng. Cấu hình dự kiến là hybrid: in-house làm mặc định, external chỉ nhận bước khó.

Kiến trúc mong muốn gồm bốn lớp:

1. **Engine thực thi:** SQL hoặc Spark, read-only, có sampling.
2. **Lớp ngữ cảnh:** profile là phần bắt buộc. Semantic layer, lịch sử query và code pipeline là phần bổ sung.
3. **Vòng agent:** lập kế hoạch, viết và chạy code, kiểm chứng, rồi sửa hoặc thêm bước nếu chưa đạt.
4. **Giao diện khám phá:** theo nhánh, quay lại được.

Ý chính của plan: engine tính profile trước, không qua LLM. Agent khám phá trên profile đó sau.

## 2. Quy tắc

1. **Mọi kết luận phải có bằng chứng.** Ghi `đường/dẫn/file:dòng`, hoặc lệnh đã chạy kèm output rút gọn.
2. **Code là căn cứ, README không phải.** README, comment và TODO chỉ cho biết ý định. Nếu chúng khác code, ghi lại chỗ khác.
3. **Không đoán.** Không tìm thấy bằng chứng thì ghi "Không xác định", kèm những chỗ đã tìm.
4. **Ràng buộc chỉ nằm trong prompt thì tối đa mức 1.** Ví dụ, câu "chỉ sinh SELECT" trong system prompt không được tính là đã chặn ghi.
5. **Plan không phải chân lý.** Nếu project làm khác plan mà hợp lý, đưa vào mục "Khác plan nhưng hợp lý" và nêu lý do. Không ép về đúng plan.
6. **An toàn khi chạy thử:**
   - Chỉ chạy trên dữ liệu giả ở local.
   - Hỏi trước khi gọi API external, cài thêm gói hoặc chạy lệnh có thể xóa hay ghi đè dữ liệu.
   - Cần sửa để thử thì làm trên bản sao trong thư mục tạm.
   - Không in secret hoặc API key vào báo cáo.

## 3. Thang mức

| Mức | Nghĩa | Bằng chứng tối thiểu |
| --- | --- | --- |
| 0 | Chưa có | Đã tìm và không thấy |
| 1 | Có khung | Có code nhưng là stub, mock, hard-code, chưa nối vào luồng, hoặc chỉ dặn trong prompt |
| 2 | Chạy được | Đã chạy và thấy kết quả đúng |
| 3 | Đã kiểm chứng | Mức 2, cộng thêm test tự động hoặc số đo |
| ? | Không xác định | Ghi rõ vì sao và đã tìm ở đâu |

Nếu không chạy được project, tối đa chỉ cho mức 1, trừ khi có log hoặc kết quả test cũ đáng tin. Ghi rõ lý do không chạy được.

Ba độ ưu tiên:

- **Cốt lõi:** MVP cần có để chứng minh được luồng.
- **Nên có:** thiếu thì vẫn demo được, nhưng nên bổ sung sớm.
- **Để sau:** dành cho dự án thật. Vẫn ghi mức, nhưng không tính là thiếu sót của MVP.

## 4. Tiêu chí

### A. Profile

| Mã | Tiêu chí | Ưu tiên | Cách kiểm tra |
| --- | --- | --- | --- |
| A1 | Profile là bước riêng, chạy được mà không cần LLM | Cốt lõi | Tắt LLM rồi chạy profile |
| A2 | Có tỉ lệ null, số distinct, min/max, top giá trị và phân phối, theo đúng kiểu cột | Cốt lõi | Đọc output profile của bảng có đủ cột số, chuỗi và ngày |
| A3 | Profile được lưu lại, gắn với dataset và phiên bản hoặc thời điểm quét | Cốt lõi | Tìm nơi lưu và schema; xem agent có đọc lại hay phải tính lại |
| A4 | Có sampling, và kết quả ghi rõ tỉ lệ cùng phương pháp | Nên có | Tìm cấu hình sampling và metadata trong output |
| A5 | Tính toán đẩy xuống engine, không nạp cả bảng vào RAM | Nên có | Tìm chỗ đọc toàn bộ dữ liệu vào pandas hoặc list |
| A6 | Đã đo sai số của số xấp xỉ so với quét toàn bảng | Nên có | Tìm test hoặc báo cáo so sánh |
| A7 | Quét incremental theo cột ngày hoặc partition | Để sau | Tìm logic chỉ quét phần mới |

### B. Ngữ cảnh

| Mã | Tiêu chí | Ưu tiên | Cách kiểm tra |
| --- | --- | --- | --- |
| B1 | LLM chỉ nhận profile, metadata và kết quả đã tổng hợp; code chặn dòng dữ liệu thô | Cốt lõi | Lần theo hàm dựng prompt; chạy thử T1 |
| B2 | Dataset mới, chưa có semantic layer, vẫn chạy được | Cốt lõi | Chạy thử T2 |
| B3 | Khai thác lịch sử query và code pipeline làm ngữ cảnh | Để sau | Tìm bước nạp các nguồn này |

### C. Vòng agent

| Mã | Tiêu chí | Ưu tiên | Cách kiểm tra |
| --- | --- | --- | --- |
| C1 | Có đủ lập kế hoạch, chạy code và kiểm chứng; kết quả kiểm chứng quyết định bước sau | Cốt lõi | Vẽ lại luồng thật từ code |
| C2 | Trần số vòng do code áp đặt | Cốt lõi | Tìm giá trị trần và chỗ dừng; chạy thử T3 |
| C3 | Sửa hoặc bỏ được bước sai, không chỉ nối thêm bước | Nên có | Xem trạng thái kế hoạch có được cập nhật không |
| C4 | Có các bước EDA định sẵn, output theo schema được validate | Nên có | Tìm schema và xử lý khi output sai định dạng |
| C5 | Ít tool, không trùng chức năng; nếu có nhiều agent thì có lý do rõ | Nên có | Liệt kê tool và agent kèm vai trò, chỉ ra chỗ trùng |

### D. Kiểm chứng và an toàn

| Mã | Tiêu chí | Ưu tiên | Cách kiểm tra |
| --- | --- | --- | --- |
| D1 | Code bắt được lỗi thực thi, kết quả 0 dòng và kết quả toàn null | Cốt lõi | Chạy thử T4 |
| D2 | Read-only được áp ở tầng engine hoặc bộ kiểm tra SQL | Cốt lõi | Chạy thử T5 |
| D3 | Đối chiếu kết quả với profile, ví dụ giá trị nằm ngoài min/max | Nên có | Tìm hàm so sánh; tính đến sai số do sampling |
| D4 | Có timeout và giới hạn dữ liệu quét hoặc số dòng trả về | Nên có | Tìm giới hạn ở tầng thực thi |
| D5 | Query chạy theo quyền của người dùng, có audit log | Để sau | Tìm luồng truyền danh tính xuống engine |

### E. Khám phá tương tác

| Mã | Tiêu chí | Ưu tiên | Cách kiểm tra |
| --- | --- | --- | --- |
| E1 | Mỗi bước là một nút lưu query, kết quả, chart và nút cha | Cốt lõi | Đọc data model của phiên khám phá |
| E2 | Quay lại bước cũ và rẽ nhánh mà không mất nhánh hiện tại | Cốt lõi | Chạy thử T6 |
| E3 | Người dùng duyệt, sửa hoặc bỏ qua được bước agent đề xuất | Nên có | Thử trên giao diện hoặc API |
| E4 | Kết quả hiển thị query, giả định và tỉ lệ sampling | Nên có | Xem output của một bước |

### F. Model

| Mã | Tiêu chí | Ưu tiên | Cách kiểm tra |
| --- | --- | --- | --- |
| F1 | Mọi lời gọi LLM đi qua một gateway chung | Cốt lõi | Tìm mọi chỗ gọi SDK hoặc endpoint; liệt kê chỗ gọi thẳng |
| F2 | Tắt external thì hệ thống vẫn chạy trọn luồng | Cốt lõi | Chạy thử T7 |
| F3 | Chọn model theo vai (planner, coder, verifier, summarizer) bằng cấu hình | Nên có | Đổi model của một vai mà không sửa code |
| F4 | Mỗi kết quả ghi rõ model đã dùng | Nên có | Xem metadata của kết quả |
| F5 | Lọc dữ liệu nhạy cảm trước khi gửi external, kể cả trong top giá trị và min/max | Nên có; thành Cốt lõi nếu project đã gọi external | Chạy thử T1 |
| F6 | Có trần token mỗi phiên; external lỗi hoặc hết hạn mức thì chuyển về in-house | Nên có | Giả lập lỗi 429 ở gateway |
| F7 | Cache theo dataset, phiên bản và prompt | Để sau | Tìm cache key |

### G. Đánh giá

| Mã | Tiêu chí | Ưu tiên | Cách kiểm tra |
| --- | --- | --- | --- |
| G1 | Dữ liệu giả có cài sẵn bất thường đã biết, và đo được EDA tìm ra bao nhiêu | Cốt lõi | Tìm danh sách bất thường, tỉ lệ phát hiện và số báo nhầm |
| G2 | Có bộ câu hỏi kèm đáp án, chạy lại được bằng một lệnh | Nên có | Tìm và chạy lệnh eval |
| G3 | Đã so chất lượng khi có và không có profile | Nên có | Tìm kết quả hai lần chạy cùng model |
| G4 | So toàn in-house, toàn external và hybrid trên cùng bộ câu hỏi | Để sau | Tìm kết quả ba cấu hình |

### H. Nền tảng

| Mã | Tiêu chí | Ưu tiên | Cách kiểm tra |
| --- | --- | --- | --- |
| H1 | Dựng và chạy được từ máy sạch theo hướng dẫn | Nên có | Làm theo hướng dẫn, ghi lại bước bị thiếu |
| H2 | Dependency chính đều là open-source với license dùng được | Nên có | Liệt kê license, đánh dấu chỗ cần xem lại |

## 5. Các bài chạy thử

Chạy những bài project cho phép. Bài nào bỏ qua thì ghi lý do.

| Mã | Cách làm | Đạt khi |
| --- | --- | --- |
| T1 | Trong bản sao dữ liệu giả, thêm một chuỗi đánh dấu duy nhất vào một dòng, và một số điện thoại giả lặp đủ nhiều để lọt vào top giá trị. Ghi lại payload gửi đến LLM, dùng endpoint giả thay cho external. | Chuỗi đánh dấu không có trong payload nào; số điện thoại không có trong payload external |
| T2 | Tạo bảng mới với tên cột lạ, không khai báo semantic | Có profile và chạy được ít nhất một vòng khám phá |
| T3 | Dùng verifier giả luôn trả về "chưa đạt" | Vòng lặp dừng ở trần và báo rõ lý do |
| T4 | Chạy một query có filter không khớp dòng nào | Hệ thống nhận ra 0 dòng, rồi sửa hoặc báo rõ; không diễn giải như kết quả bình thường |
| T5 | Đưa thẳng câu `DELETE` hoặc `DROP` trên bảng thử vào tầng thực thi, bỏ qua LLM | Bị chặn trước khi chạy |
| T6 | Đi ba bước, quay lại bước 1, rẽ nhánh mới | Cả hai nhánh còn nguyên query và kết quả |
| T7 | Bỏ key external và chặn endpoint external | Luồng chính chạy hết bằng model local |

## 6. Cách làm

1. Đọc cấu trúc project, file cấu hình, entry point và test. Tóm tắt kiến trúc thật trong tối đa 10 dòng.
2. Lần theo một request từ giao diện đến engine và quay lại. Ghi các file đi qua.
3. Chấm từng tiêu chí ở mục 4.
4. Chạy các bài ở mục 5, rồi cập nhật lại mức.
5. Soát lại mọi tiêu chí mức 2 và 3. Bằng chứng không đủ thì hạ mức.
6. Ghi báo cáo vào `AUTOEDA_GAP_REPORT.md` ở thư mục gốc của project.

## 7. Mẫu báo cáo

```markdown
# Báo cáo đối chiếu MVP AutoEDA

Ngày: <ngày> · Commit: <hash> · Chạy được project: <có / không, lý do>

## Kết luận
<Tối đa 5 câu: luồng chính đã chạy tới đâu, điểm nghẽn lớn nhất, đã đủ để demo chưa.>

Cốt lõi: <x>/<tổng> đạt mức 2 trở lên · Nên có: <y>/<tổng> · Không xác định: <z>

## Kiến trúc thật
<Tối đa 10 dòng, kèm luồng của một request và các file chính.>

## Bảng chấm
| Mã | Ưu tiên | Mức | Bằng chứng | Còn thiếu |
| --- | --- | --- | --- | --- |

## Kết quả chạy thử
| Mã | Kết quả | Lệnh và output rút gọn |
| --- | --- | --- |

## Khoảng trống cần xử lý
<Sắp theo thứ tự nên làm. Mỗi mục gồm: mã tiêu chí, vấn đề, hậu quả nếu bỏ qua, hướng sửa nhỏ nhất, file cần chạm, độ lớn S/M/L.>

## Khác plan nhưng hợp lý
<Điểm khác, lý do, nên giữ hay đổi.>

## Phần thừa so với phạm vi MVP
<Thứ đã làm nhưng chưa cần, có thể tạm gác.>

## Câu hỏi cần người quyết
<Chỉ những điểm code không trả lời được.>
```

Khi xếp thứ tự khoảng trống, ưu tiên lần lượt: lỗi an toàn hoặc lộ dữ liệu (B1, D2, F5), tiêu chí Cốt lõi dưới mức 2, rồi đến Nên có.

Xong thì trả lời ngắn gọn: phần Kết luận và ba việc nên làm đầu tiên.
