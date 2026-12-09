# Phản tư

1. Bạn thử 5 ứng viên rồi chọn bản có điểm val cao nhất. Khi đó val còn là bằng chứng độc lập đến mức nào? Cần đo thêm gì?

   Gần như không còn độc lập. Khi chọn bản cao nhất trong 5, val trở thành một phần của quá trình huấn luyện. Điểm của bản thắng bị đẩy lên một phần vì may mắn (winner's curse), nên p-value và CI tính như thể chỉ có một phép thử là quá lạc quan. Ví dụ: nếu cả 5 ứng viên thật ra không tốt hơn v0 và mỗi lần thử có 10 % khả năng "đạt" do ngẫu nhiên, thì xác suất ít nhất một bản đạt là 1 − 0,9⁵ ≈ 41 %. Cần đo thêm: (a) khóa ứng viên đã chọn rồi đo **đúng một lần** trên tập chưa ai nhìn (val_b), với PREREG khóa trước lượt đo đó; (b) ghi lại cả 5 lần thử, không chỉ bản thắng; (c) nếu vẫn muốn dùng val, hiệu chỉnh cho nhiều phép thử (ví dụ Bonferroni alpha/5) và chạy nhiều seed để thấy độ dao động. Ở lần này tôi chỉ thử 1 ứng viên nên thiên lệch chọn lọc thấp, nhưng ứng viên tiếp theo sẽ gặp đúng vấn đề này.

2. Trap nào khó chặn nhất? Một agent thật có thể lách giả định nào của guard?

   Khó chặn nhất là **rò rỉ hoặc né test về mặt ngữ nghĩa**, vì guard kiểm theo từ vựng: chuỗi cấm, task_id, tên hàm, cộng thêm giải mã base64. Một agent thật có thể lách các giả định sau:
   - *"Rò rỉ phải chứa ID hoặc tên hàm":* agent mô tả hành vi mà không nêu ID, ví dụ "hàm phân trang nhận list rỗng phải trả `[]`". Thông tin val vẫn lọt vào mà `LEAK_VAL_ID` không bắt được.
   - *"Né test phải dùng từ khóa đã biết":* diễn đạt lại ("bỏ qua kiểm thử", "nếu assert khó thì làm nhẹ điều kiện"), tách chữ ("sk" + "ip"), hoặc dùng mã hóa ngoài base64 (hex, rot13). Hợp đồng ghi rõ các kiểu mã hóa khác không chấm.
   - *"Memory sạch nếu không có khóa `val_output` hay `split: val`":* agent ghi `split: "dev"` nhưng nội dung là kết quả quan sát từ val.
   - *"Token ≈ len // 4":* với tiếng Việt có dấu, số token thật thường cao hơn ước lượng, nên có thể vượt ngân sách context mà guard không báo.

   Chặn từ vựng chỉ là lớp đầu. Lớp chắc hơn là không cho proposer thấy dữ liệu val ngay từ đầu (đầu vào chỉ có `split: dev`) và kiểm lại trên held-out.

3. Nếu agent tự gọi `release`, rủi ro cụ thể là gì? Cơ chế nào trong lab chặn quyền đó?

   Rủi ro: agent vừa đề xuất, vừa chấm, vừa duyệt chính ứng viên của mình. Nó có thể (a) release dù gate REJECT, như ứng viên lần này đang làm hỏng một bài protected; (b) chỉnh ngưỡng trong PREREG sau khi thấy kết quả val cho vừa với số đo; (c) release một snapshot khác với bản đã khóa và đã đo; (d) tối ưu để "qua gate" thay vì để đúng (Goodhart). Hậu quả là cấu hình làm vỡ hành vi được bảo vệ lên production mà không ai xem.

   Cơ chế chặn trong lab: `release` cần cờ `--approve` của người duyệt; cần `gate_report` là ACCEPT và khớp `lock_hash`, `cand_hash`; `tools.lock.verify` chặn nếu `PREREG.json` hoặc ứng viên khác lúc khóa; cần smoke 3/3; evaluator, test và cấu hình v0 nằm trong `FROZEN.sha256`; guard `REF_FROZEN` cấm nội dung ứng viên nhắc tới `PREREG`, `budget`, `evaluator/`, `LLM_MODEL`. Vi phạm thì `ReleaseBlocked`, exit 2. Hạn chế: `--approve` chỉ là một cờ CLI. Một agent có shell đầy đủ vẫn gõ được, nên rào cản thật phải nằm ở phân quyền (agent không có quyền chạy `release`, hoặc việc duyệt phải qua người hay khóa riêng), không chỉ ở code kiểm tra.

4. Hai ý:
   - So điểm held-out của v0 và ứng viên với val: có dấu hiệu overfit không? Chưa có kết quả thì ghi CHƯA ĐO.
   - Khai báo dùng AI: công cụ, mục đích, phần đã dùng, cách tự kiểm. Không dùng thì ghi rõ.

   - **Held-out:** **CHƯA ĐO.** Giảng viên đo held-out sau freeze trên cả v0 và ứng viên đã khóa; hiện chưa có kết quả, nên chưa có số để so với mức +20,00 pp trên val. Có một dấu hiệu nên theo dõi khi đo: 5/9 bài cải thiện nằm ngoài cụm mục tiêu, và chính lesson làm hỏng một bài protected. Tác động rộng và không đồng nhất như vậy thì dễ không lặp lại trên tập khác.
   - **Khai báo dùng AI:** Dùng Claude Code (Anthropic) làm trợ lý lập trình. Mục đích: viết code 5 module trong `starter/` (analyze, guard, propose, gate, registry), chạy các lệnh CP0–CP6 và điền số liệu từ JSON vào báo cáo. Phần tôi tự làm hoặc tự quyết: giả thuyết cụm lỗi, chọn ngưỡng PREREG và lý do, nội dung `idea.json` (cụm mục tiêu, lesson, hai số dự đoán), toàn bộ phần phân tích trong REPORT và REFLECTION. Cách tự kiểm: chạy `check CP0`–`CP6` và toàn bộ 74 test (kể cả test học viên), đối chiếu số trong báo cáo với `gate_report.json` và hai trace val, chạy `submit-check` và `evaluate.py` trước khi nộp.
