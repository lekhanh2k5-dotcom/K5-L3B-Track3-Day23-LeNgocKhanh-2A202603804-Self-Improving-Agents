# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | mock (offline, 0 USD), model ghi trong trace `qwen/qwen3-coder-30b-a3b-instruct`, seed 2311, cùng mode cho cả hai nhánh val |
| Lý do chọn ngưỡng trước val | Val chỉ có 40 cặp nên b − c ≥ 4 (+10 pp) là mức tăng tối thiểu đủ rõ; cho phép tối đa 2 bài bị làm hỏng nhưng không bài protected nào; giới hạn token +20 % để tránh cải thiện nhờ nhồi context; không bắt buộc p < alpha vì với 40 cặp McNemar khó đạt ý nghĩa thống kê, nhưng vẫn báo p và CI. |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không. Ứng viên do `run.py propose` tạo từ `submission/idea.json` (`used_example: false`, `edited_by_human: false`) |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | a27005cdb0f514707ff746569ea8ef132f0b97b6227e6ce4527ab428f16db7d4 |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 10 pp |
| Dự đoán Δtoken | 5 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 19 / 9 / 1 / 11 |
| Hồi quy protected | 1 |
| Δpass | 20,00 pp |
| McNemar exact p | 0,0215 |
| Khoảng tin cậy 90 % | 7,50 đến 32,50 pp |
| Δtoken | 11,64 % |
| Quyết định | REJECT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Lesson có 3 câu. **Câu 1** (từ chối input rỗng và size/window ≤ 0 bằng `ValueError`) lấy từ cụm `chunk:edge_empty` gồm `dev-chunk-50ce085b3a`, `dev-chunk-5a0b7d48d0`, `dev-chunk-f227677edf`. Cả ba bài đều có event `test_result` trượt với tag `edge_empty`, và issue của `dev-chunk-50ce085b3a` ghi rõ "Reject empty input and nonpositive size". **Câu 3** (giữ batch cuối thiếu phần tử) cũng lấy từ issue đó ("keep the final partial batch"). **Câu 2** (từ chối window dài hơn input) lấy từ cụm `moving_average:edge_window` (3 bài), nhưng không bài nào của cụm này nằm trong `evidence_task_ids`, nên câu này có bằng chứng yếu hơn hai câu kia. Lesson không nhắm tới cụm `dedupe:edge_order`. |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | **REJECT** (exit 1), chỉ có một lý do: `c_protected = 1` vượt `max_protected_broken = 0`. Các ngưỡng còn lại đều đạt: b − c = 8 ≥ 4 (Δpass +20,00 pp ≥ +10 pp); c = 1 ≤ 2 bài được phép làm hỏng; Δtoken +11,64 % ≤ +20 %; critical = 0. Significance không bật trong PREREG, nên p = 0,0215 và CI 90 % [7,50; 32,50] pp chỉ để báo cáo, không tham gia quyết định. |
| Δpass và Δtoken: dự đoán so với đo thật | Δpass dự đoán +10 pp, đo được +20,00 pp: v0 đạt 20/40, v1 đạt 28/40. Mức tăng gấp đôi dự đoán là vì lesson viết chung nên lan sang họ khác: chỉ 4/9 bài cải thiện thuộc `chunk`, 5 bài còn lại thuộc 5 họ khác. Δtoken dự đoán +5 %, đo được +11,64 % (466,55 → 520,88 token/tác vụ). Tức là tôi đánh giá thấp chi phí: không chỉ prompt dài thêm, có thể agent cũng sinh thêm code kiểm tra (giả thuyết). Cả hai dự đoán đều lệch khoảng 2 lần, nên mô hình nhân quả của tôi về tác động của lesson còn thô. |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | **Cải thiện (b = 9):** `chunk` ×4 (`val-chunk-09ac7d7dec`, `-0cb759c88b`, `-3877a78313`, `-aca6163b3d`), đúng cụm mục tiêu; ngoài ra `merge_config`, `normalize_name`, `paginate` (`val-paginate-2f5a39369a`), `parse_ts`, `round_money`, mỗi họ 1 bài. **Bị làm hỏng (c = 1):** `val-paginate-0e8af1df35`, **protected**. Giả thuyết: với phân trang, list rỗng thường là input hợp lệ (trả về trang rỗng). Lesson ra lệnh vô điều kiện "reject empty input / nonpositive size", nên agent thêm `ValueError` và làm vỡ đúng hành vi mà test protected giữ. Cùng họ `paginate` có một bài lên và một bài xuống, nghĩa là tác động của lesson phụ thuộc vào đặc tả input rỗng của từng bài chứ không đồng nhất theo họ. Trace v1 ghi `failed_tags = edge_bounds` (reason: "Trượt ca biên"), phù hợp với giả thuyết về ca biên rỗng/vượt trang. |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | (1) Chỉ có 40 cặp, và chỉ m = b + c = 10 cặp đổi kết quả. CI rộng từ 7,5 đến 32,5 pp, đổi 1–2 bài là kết luận về độ lớn đã thay đổi. (2) Chỉ 8 bài protected, nên một bài duy nhất quyết định REJECT. Ngưỡng này nghiêm có chủ đích nhưng rất nhạy với nhiễu. (3) Chạy ở mode mock, một seed (2311), một lượt: không đo được độ dao động của LLM thật. (4) Mỗi họ chỉ có 5 bài, nên tác động theo họ (ví dụ `chunk` 0/5 → 4/5) dựa trên rất ít mẫu. (5) Lần này chỉ có 1 ứng viên nên thiên lệch do chọn trên val còn thấp. Nhưng từ giờ val đã bị nhìn (biết bài paginate nào hỏng), mọi ứng viên sửa theo đó mà đo lại trên chính val sẽ không còn là bằng chứng độc lập. |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | **CHƯA ĐO.** Giảng viên đo held-out sau freeze trên cả v0 và ứng viên đã khóa; hiện chưa có kết quả. Do đó chưa biết mức +20 pp có giữ được ngoài val hay không. |
| Bước tiếp theo và cách kiểm chứng | Không release; `ACTIVE` giữ v0 (drill rollback về v0 đạt smoke 3/3). Bước tiếp: (1) Đọc `reason` của bài paginate bị hỏng để xác nhận giả thuyết input rỗng. (2) Viết lại lesson theo điều kiện, chỉ dựa trên dev: "chỉ ném `ValueError` với input rỗng hoặc size ≤ 0 khi issue hoặc test hiện có yêu cầu; nếu không thì trả kết quả rỗng", và bỏ hoặc tách câu 2 nếu không bổ sung được bằng chứng dev cho `moving_average`. Không đưa task_id hay tên hàm của val vào (guard `LEAK_VAL_ID`). (3) Chạy dev v1 kiểm tra trước, rồi khóa PREREG mới trước khi đo. (4) Vì val đã bị nhìn, coi kết quả val lần sau là tham khảo; quyết định release dựa trên một lượt đo duy nhất trên val_b (held-out). Tiêu chí: Δpass > 0, c_protected = 0, Δtoken ≤ +20 %. |
