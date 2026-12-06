# BẢN KÊ KHAI ĐÓNG GÓP & TÍNH TRUNG THỰC HỌC THUẬT (`CONTRIBUTION.md`)

**Tên Đồ án:** Đề 03 — Trợ lý Xử lý Yêu cầu Nội bộ Phòng R&D Y sinh (Tool Calling • Workflow State Machine • Approval Gate)  
**Đơn vị ứng dụng thực tế:** Phòng Nghiên cứu & Phát triển (R&D) — Công ty TNHH Giải pháp Y sinh ABT

---

## 1. Phân định Phần Kế thừa từ Khóa học & Phần Tự Xây dựng Mới

### 1.1. Phần kế thừa từ khung lý thuyết của khóa học & đề bài
- Khung yêu cầu nghiệp vụ cốt lõi của **Đề 03** trong tài liệu *Đề bài Đồ án Cuối khóa GenAI Ứng dụng trong Doanh nghiệp*: mô hình máy trạng thái xử lý ticket nội bộ, nguyên tắc tách biệt phân tích của LLM với cổng phê duyệt con người (Human-in-the-Loop) và tiêu chí đánh giá 40 ca kiểm thử (30 chức năng, 5 bảo mật, 5 lỗi & phục hồi).
- Tư duy thiết kế Agent an toàn từ bài giảng khóa học: ép kiểu đầu ra có cấu trúc (Structured Outputs), giới hạn bước lặp (`MAX_AGENT_STEPS`), kiểm soát timeout và đối sánh với hệ thống Baseline đơn lẻ.

### 1.2. Phần do học viên / nhóm tự thiết kế và phát triển 100% cho bài toán riêng
- ** Ngữ cảnh hóa sâu cho doanh nghiệp công nghệ sinh học thực tế (ABT Biotech R&D):** Xây dựng mới hoàn toàn hệ thống 14 chính sách nội bộ (`POL-01`..`POL-14`) bám sát chuẩn ISO 13485 / ISO 17025 (kiểm soát hạn hiệu chuẩn thiết bị `EQ-CENT-02`, hạn mức sàng lọc enzyme lõi $\le 10$ lọ, phân tách kho công thức mật `NAS-PRJ-ENZ-SECRET`), danh mục 18 tài sản phòng Lab và 64 ticket thực tế của 7 vị trí nhân sự R&D.
- **Kiến trúc Bảo mật Đa tầng tại Backend (`app/db.py`, `app/main.py`, `app/tools_and_algorithms.py`):**
  - Cơ chế xác thực chữ ký số HMAC-SHA256 phía Server, chặn tuyệt đối giả mạo `role` / `approver_id` từ phía client.
  - Cô lập hoàn toàn công cụ thực thi `tool_execute_controlled_action` khỏi danh sách tool của LLM.
  - Cơ chế khóa băm SHA-256 (`payload_sha256` & `approved_payload_sha256`): tự động vô hiệu hóa phê duyệt cũ (`is_valid = 0`) nếu bất kỳ tham số nào bị sửa đổi sau thời điểm duyệt (`POL-13`).
  - Cơ chế thực thi đúng 1 lần (`idempotency_records`) cho cả thao tác phê duyệt và thực thi, chống trừ kho đúp khi đứt mạng 504 + retry (`POL-14`).
- **Cài đặt 2 Thuật toán Mở rộng (Trang 8 Đề bài):**
  - Hàng đợi ưu tiên SLA dựa trên cấu trúc dữ liệu **Binary Min-Heap (`heapq`)** độ phức tạp $O(N \log N)$.
  - Bộ phát hiện phiếu gửi trùng 2 tầng bằng **Hash Map $O(1)$** kết hợp độ tương đồng tập từ khóa **Jaccard $\ge 0.78$**.
- **Giao diện Quản trị Web 4 Phân hệ (`app/static/index.html`) & Bộ Kiểm thử Tự động (`scripts/run_eval.py`).**

---

## 2. Công bố Minh bạch Công cụ AI Sử dụng Trong Quá trình Phát triển

Tuân thủ quy định về tính trung thực kỹ thuật của khóa học, dự án công bố rõ các công cụ AI đã sử dụng:
1. **Mô hình tích hợp trong sản phẩm chạy thật (Runtime LLM):** **Anthropic Claude API (`claude-sonnet-4-6`)** thông qua thư viện chính thức `anthropic` Python SDK, kết hợp chế độ kiểm thử tất định `mock[SIMULATED_MODE]` khi chạy offline không có API key.
2. **Công cụ hỗ trợ lập trình, kiểm thử & dựng bản trình diễn (Development Assistant):** Sử dụng trợ lý AI **Antigravity / Claude** để hỗ trợ cấu trúc mã FastAPI/HTML, sinh kịch bản dữ liệu mẫu tổng hợp (`seed_db.py`), xuất bản in PDF ReportLab và điều khiển trình duyệt Playwright kết xuất video trình diễn giao diện chạy thật có phụ đề thuyết minh Tiếng Việt (`scripts/generate_demo_video.py`). Toàn bộ logic nghiệp vụ R&D của Công ty ABT, quy định chính sách, phân quyền nhân sự và kết quả 40 ca kiểm thử trên Claude API thật đều được thực thi và kiểm chứng trực tiếp trên hệ thống.

---

## 3. Phân công Trách nhiệm Thực hiện

*(Ghi chú: Đồ án được thực hiện bởi học viên ứng dụng trực tiếp cho bài toán quản trị R&D tại doanh nghiệp; nếu nộp cá nhân thì 1 thành viên phụ trách toàn bộ 100% các hạng mục dưới đây)*

| Thành viên | Vai trò | Hạng mục Phụ trách Chính | Tỷ lệ Đóng góp |
|---|---|---|---|
| **Học viên thực hiện chính (Phụ trách R&D - ABT)** | Kiến trúc sư Hệ thống, Nghiệp vụ R&D & Kiểm thử | Xác định bài toán thực tế tại ABT, chuẩn hóa 14 quy định chính sách ISO/SLA, thiết kế cơ sở dữ liệu & phân quyền RBAC, tích hợp Claude API, kiểm thử nghiệm thu 40 ca và thực hiện Video Demo. | 100% |

---

## 4. Các Hạng mục Chưa Hoàn thành / Nằm Ngoài Phạm vi Đồ án (Known Scope Boundaries)

1. **Kết nối API vật lý tới ổ mạng Synology NAS & Hệ thống Active Directory:** Trong phạm vi đồ án cuối khóa (tuân thủ yêu cầu *"không bắt buộc tích hợp hệ thống ngoài thật có rủi ro cao"* ở Trang 2 Đề bài), thao tác cấp quyền NAS và trừ kho Enzyme được thực hiện trên cơ sở dữ liệu SQLite nội bộ (`user_grants_and_allocations` & `assets_and_apps`) thay vì ghi trực tiếp vào máy chủ NAS sản xuất của công ty.
2. **Thông báo đẩy qua Email / Zalo / Microsoft Teams:** Hệ thống hiện cập nhật trạng thái thời gian thực trên Màn hình Cổng Phê duyệt Web UI thay vì gửi email/tin nhắn ra kênh bên ngoài.
3. **Chuyển đổi sang PostgreSQL đa tiến trình:** Hiện dùng SQLite để đảm bảo tính đóng gói gọn nhẹ, tái lập 100% bằng 1 dòng lệnh khi chấm bài.
