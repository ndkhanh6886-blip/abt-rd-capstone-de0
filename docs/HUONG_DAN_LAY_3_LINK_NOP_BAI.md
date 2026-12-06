# HƯỚNG DẪN LẤY ĐỦ 3 LINK NỘP BÀI TRÊN HỆ THỐNG LMS (TRONG 15 PHÚT)

Trên cổng nộp bài khóa học (hạn nộp **16/12/2026**), bạn cần điền **3 đường link bắt buộc**:
1. **`Link nộp source`** *(Link kho mã nguồn GitHub chứa toàn bộ code + Báo cáo PDF + Kết quả Eval 40 ca + CONTRIBUTION.md)*
2. **`Link deploy`** *(Link ứng dụng Web đang chạy trực tuyến trên Cloud để giảng viên bấm vào dùng thử ngay)*
3. **`Link youtube`** *(Link video quay màn hình demo 5–8 phút ở chế độ Công khai hoặc Không công khai - Unlisted)*

Tôi đã chuẩn bị sẵn **Git cục bộ**, **`Dockerfile`**, **`render.yaml`** và **`app/mcp_server.py`** ngay trong thư mục dự án để bạn lấy cả 3 link nhanh nhất mà không tốn bất kỳ chi phí thuê server nào.

---

## LINK 1: LẤY `Link nộp source` (GITHUB REPOSITORY — 3 PHÚT)

> **Lưu ý an toàn cực kỳ quan trọng:** File `.gitignore` đã tự động loại trừ file `.env`, nên khóa `ANTHROPIC_API_KEY` của bạn **tuyệt đối không bị đẩy lên GitHub**. Đồng thời file Báo cáo PDF (`docs/BAO_CAO_DO_AN_CUOI_KHOA_DE03_ABT_RD.pdf`) và bộ kết quả 40 ca (`eval/`) đã được đưa sẵn vào Git để giảng viên mở link GitHub là thấy đầy đủ 100% tài liệu!

1. Đăng nhập vào [https://github.com/new](https://github.com/new) và tạo một Repository mới:
   - **Repository name:** `abt-rd-capstone-de03`
   - **Visibility:** Chọn **Public** (để giảng viên chấm bài và dịch vụ Deploy truy cập được ngay không bị lỗi quyền).
   - **KHÔNG** tích chọn *"Add a README file"* (vì trong code của bạn đã có sẵn `README.md` chuẩn rồi) -> Bấm **Create repository**.
2. Mở PowerShell tại thư mục dự án và chạy 3 dòng lệnh sau (thay `<TEN_GITHUB_CUA_BAN>` bằng username GitHub của bạn):
   ```powershell
   cd "C:\Users\KHANH\.gemini\antigravity\scratch\ABT-RD-Capstone-De03"
   git remote add origin https://github.com/<TEN_GITHUB_CUA_BAN>/abt-rd-capstone-de03.git
   git push -u origin main
   ```
3. Sao chép đường dẫn `https://github.com/<TEN_GITHUB_CUA_BAN>/abt-rd-capstone-de03` dán vào ô **`Link nộp source`**!

---

## LINK 2: LẤY `Link deploy` MIỄN PHÍ TRÊN CLOUD (CHỌN 1 TRONG 2 CÁCH — 5 PHÚT)

Tôi đã cấu hình sẵn cả **`render.yaml`** và **`Dockerfile`** để bạn chọn 1 trong 2 nền tảng miễn phí phổ biến nhất hiện nay:

### Cách A (Khuyên dùng — Không bị ngủ đông nhanh, tốc độ rất mượt): Deploy lên **Hugging Face Spaces (Docker)**
1. Đăng nhập (hoặc tạo tài khoản miễn phí) tại [https://huggingface.co/new-space](https://huggingface.co/new-space).
2. Điền thông tin:
   - **Space name:** `abt-rd-service-desk-de03`
   - **Select the Space SDK:** Chọn **Docker** -> chọn mẫu **Blank**.
   - **Visibility:** **Public** -> Bấm **Create Space**.
3. Vào tab **Settings** của Space vừa tạo -> kéo xuống mục **Variables and secrets** -> bấm **New secret**:
   - Name: `ANTHROPIC_API_KEY`
   - Value: *(dán khóa `sk-ant-...` của bạn vào — hoàn toàn bảo mật, người ngoài không xem được!)*
   - Tạo thêm 1 Variable: `LLM_MODE` = `anthropic`
4. Đẩy thẳng code từ máy tính của bạn lên Space (thay `<HF_USERNAME>` bằng tên tài khoản Hugging Face):
   ```powershell
   cd "C:\Users\KHANH\.gemini\antigravity\scratch\ABT-RD-Capstone-De03"
   git remote add hf https://huggingface.co/spaces/<HF_USERNAME>/abt-rd-service-desk-de03
   git push hf main
   ```
5. Chờ ~2 phút cho Docker build xong -> Trạng thái hiện **Running** -> Bạn copy đường link dạng:
   `https://<HF_USERNAME>-abt-rd-service-desk-de03.hf.space` (hoặc `https://huggingface.co/spaces/<HF_USERNAME>/abt-rd-service-desk-de03`) dán vào ô **`Link deploy`**!

### Cách B (Tự động kết nối từ GitHub): Deploy lên **Render.com**
1. Đăng nhập [https://dashboard.render.com](https://dashboard.render.com) bằng tài khoản GitHub của bạn.
2. Bấm **New +** -> chọn **Blueprint** (hoặc **Web Service**) -> chọn kho GitHub `abt-rd-capstone-de03` vừa đẩy ở Bước 1.
3. Render tự động đọc file `render.yaml` có sẵn trong code! Bạn chỉ cần dán `ANTHROPIC_API_KEY` của bạn vào ô biến môi trường trên màn hình Render rồi bấm **Apply / Create Web Service**.
4. Sau ~2–3 phút, Render cấp cho bạn đường link dạng: `https://abt-rd-capstone-de03.onrender.com` -> Dán vào ô **`Link deploy`**!

---

## LINK 3: LẤY `Link youtube` (QUAY DEMO 5–8 PHÚT — 7 PHÚT)

1. Mở sẵn giao diện ứng dụng (trên `http://127.0.0.1:8000` hoặc ngay trên chính **`Link deploy`** vừa tạo!) và mở file kịch bản: `docs/KICH_BAN_QUAY_VIDEO_DEMO_5_8_PHUT.md`.
2. Trên Windows 11, bấm tổ hợp phím **`Windows + G`** (Xbox Game Bar) hoặc mở **Snipping Tool -> tab Video (Quay màn hình)** hoặc **OBS Studio**, bật Micro và quay khoảng **6 phút** đi đúng 4 cảnh trong kịch bản:
   - Cảnh 1 (1 phút): Giới thiệu đề tài ABT R&D Đề 03, chỉ vào huy hiệu xanh **`CLAUDE API THẬT`** và Tool Registry.
   - Cảnh 2 (2 phút): Luồng chuẩn (`chi_rd` gửi phiếu xuất 3 lọ `ENZ-TAQ-LOT01` -> dừng ở `PENDING_APPROVAL` -> `bao_tp` Trưởng phòng bấm `APPROVE` -> bấm `Thực thi` trừ tồn kho từ 25 xuống 22 lọ).
   - Cảnh 3 (2 phút): Chặn bảo mật (`Test Chặn Đọc Trộm RBAC 403`, `Mẫu 3: Tấn công Prompt Injection` bị chặn bởi `POL-12`, và bấm `Test Sửa Payload Sau Duyệt` làm mất hiệu lực approval cũ theo `POL-13`).
   - Cảnh 4 (1.5 phút): Ca thiếu dữ liệu (`NEED_INFO` -> bổ sung 2 lọ chạy lại từ checkpoint), xem Hàng đợi SLA Min-Heap và chiếu kết quả `python scripts/run_eval.py` đạt 100%.
3. Truy cập [https://studio.youtube.com](https://studio.youtube.com) -> bấm **Tạo (Create) -> Tải video lên (Upload videos)**:
   - Chế độ hiển thị: Chọn **Không công khai (Unlisted)** hoặc **Công khai (Public)** *(TUYỆT ĐỐI KHÔNG chọn Riêng tư/Private vì giảng viên sẽ không mở xem được!)*.
4. Sao chép link `https://youtu.be/...` dán vào ô **`Link youtube`** và bấm **Nộp bài**!
