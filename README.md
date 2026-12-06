---
title: ABT Biotech R&D Service Desk Agent (De 03)
emoji: 🧬
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
---

# ABT Biotech R&D — Trợ lý Xử lý Yêu cầu Nội bộ (Đồ án Cuối khóa GenAI - Đề 03)

Hệ thống phần mềm Web + REST API tích hợp **Anthropic Claude Agent (Tool Calling • State Machine • Human-in-the-Loop Approval Gate • RBAC Backend)** phục vụ xử lý yêu cầu nội bộ tại **Phòng R&D — Công ty TNHH Giải pháp Y sinh ABT** (tuân thủ ISO 13485 / ISO 9001).

---

## 1. Điểm nhấn Kiến trúc: Hợp nhất Quản trị Dự án R&D Stage-Gate & Trợ lý AI Đề 03

- **Trục Trung tâm — Quản lý Dự án Nghiên cứu Mới & Cải tiến Sản phẩm (ECR) theo 6 Cổng Stage-Gate (`Gate 0 -> Gate 5` chuẩn ISO 13485 / ISO 9001):**
  - Quản lý trực tiếp 6 đề tài thực tế của 4 mảng sản phẩm tại ABT (`RD-2026-001`..`004`, `ECR-2026-001`..`002`), chỉ tiêu đầu ra định lượng (KPIs), danh mục SOP thử nghiệm và nhật ký kết quả thực nghiệm kèm đường dẫn file ảnh trên NAS.
  - Từ trong từng dự án, nghiên cứu viên bấm **Trình Trưởng phòng Mở khóa Cổng tiếp theo** hoặc **Xin xuất Enzyme / Mượn máy Lab** $\rightarrow$ khi Trưởng phòng ký duyệt và thực thi, **dự án tự động nhảy Cổng (ví dụ từ Gate 1 sang Gate 2)** và cập nhật sổ tiêu hao vật tư của dự án!
- **3 Nhóm yêu cầu nội bộ thực tế tại phòng Lab R&D**:
  1. `SOFTWARE_LIMS_SUPPORT`: Cài đặt phần mềm đọc dữ liệu thiết bị (`APP-CFX-MAESTRO`, `APP-UNICORN-FPLC`), mở khóa phiên `APP-LIMS-OP`, chặn quyền `APP-LIMS-ADMIN` (`POL-03`).
  2. `EQUIPMENT_REAGENT_ALLOCATION`: Đăng ký mượn thiết bị đo chủ lực (`EQ-QPCR-01`, `EQ-EXTR-01`, `EQ-PROT-01`...) và xuất kho lô Enzyme lõi (`ENZ-TAQ-LOT01`, `ENZ-PK-LOT02`...), chặn thiết bị đang hết hạn hiệu chuẩn `EQ-CENT-02` (`POL-07`) hoặc vượt trần 10 lọ (`POL-06`).
  3. `PROJECT_GATE_ACCESS`: Cấp quyền thư mục dự án trên ổ mạng NAS (`NAS-PRJ-IVD-EXTR`, `NAS-PRJ-QPCR-VET`) và mở cổng Stage-Gate, chặn kho công thức mật `NAS-PRJ-ENZ-SECRET` (`POL-09`).
- **Tách biệt Công cụ Đọc (LLM Triage) và Công cụ Ghi Có Kiểm soát (Backend-Isolated)**:
  - LLM chỉ được gọi các công cụ đọc (`tool_find_duplicate_or_related`, `tool_search_policies`, `tool_lookup_asset_and_grants`) và trả kết quả qua Pydantic Schema `TriageStructuredOutput`.
  - Công cụ thực thi `tool_execute_controlled_action` bị **cô lập hoàn toàn khỏi LLM**, kiểm tra cứng tại Backend: vai trò `SUPPORT/APPROVER`, bản ghi hợp lệ trong bảng `approvals`, nguyên tắc bất kiêm nhiệm `approver_id != requester_id` (`POL-11`), khớp chữ ký băm `payload_sha256` (`POL-13`) và chống thực thi lặp qua `idempotency_key` (`POL-14`).
- **2 Thuật toán Mở rộng tối ưu vận hành (Trang 8 Đề bài)**:
  - **Min-Heap Priority Queue (`heapq`, $O(N \log N)$)**: Sắp xếp hàng đợi SLA tự động ưu tiên ca `CRITICAL (2h)` -> `HIGH (8h)` -> `MEDIUM (24h)` -> `LOW (48h)`.
  - **Hash Map Fingerprint $O(1)$ + Token Jaccard ($\ge 0.78$)**: Tự động phát hiện và gom đóng phiếu gửi trùng ngay trước khi gọi API mô hình ngôn ngữ.

---

## 2. Cấu trúc Thư mục Nộp bài

```text
ABT-RD-Capstone-De03/
├── app/
│   ├── main.py                  # FastAPI REST API + Phân quyền RBAC cứng phía Server
│   ├── agent_engine.py          # Vòng lặp Claude API Tool-Calling + Chế độ mock[SIMULATED_MODE] + Baseline
│   ├── tools_and_algorithms.py  # 5 Tools nghiệp vụ + Thuật toán Min-Heap SLA & Hash Map chống trùng
│   ├── db.py                    # SQLite Schema (8 bảng), Signed HMAC Token, SHA-256 Payload Lock, Redaction
│   ├── schemas.py               # Pydantic v2 Models & TriageStructuredOutput
│   └── static/index.html        # Giao diện Web 4 phân hệ chuyên biệt cho Đề 03
├── scripts/
│   ├── seed_db.py               # Khởi tạo & Reset dữ liệu mẫu (7 users, 14 policies, 18 assets, 64 tickets)
│   ├── run_eval.py              # Chạy bộ kiểm thử tự động 40 ca (10 tuning + 30 independent test)
│   └── generate_capstone_report_pdf.py # Xuất Báo cáo PDF tiếng Việt (9 trang chuẩn khung 8-12 trang)
├── eval/
│   ├── eval_dataset_40_cases.json # Định nghĩa 40 test cases tách sẵn tuning/test
│   ├── results_40_cases.csv       # Kết quả chi tiết từng ca (Baseline vs Full System)
│   ├── results_summary.json       # Thống kê tổng hợp tỷ lệ pass & độ trễ p50/p95
│   └── traces_redacted.jsonl      # Nhật ký kiểm toán 89 bước chạy đã ẩn sạch thông tin nhạy cảm
├── docs/
│   ├── BAO_CAO_DO_AN_CUOI_KHOA_DE03_ABT_RD.pdf # Báo cáo PDF chính thức (8-12 trang)
│   └── KICH_BAN_QUAY_VIDEO_DEMO_5_8_PHUT.md    # Kịch bản quay video demo từng phút
├── .env.example                 # Mẫu cấu hình biến môi trường (KHÔNG chứa API key thật)
├── requirements.txt             # Danh sách thư viện Python
├── CONTRIBUTION.md              # Bản kê khai đóng góp, công cụ AI hỗ trợ & giới hạn hệ thống
└── CHAY_UNG_DUNG_DO_AN.bat      # Khởi động nhanh 1 chạm trên Windows
```

---

## 3. Hướng dẫn Cài đặt & Chạy Hệ thống

### Bước 1: Cài đặt thư viện
Yêu cầu Python 3.10+ (khuyến nghị Python 3.11):
```powershell
pip install -r requirements.txt
```

### Bước 2: Cấu hình Anthropic Claude API (hoặc chạy chế độ Kiểm thử Offline)
1. Sao chép file `.env.example` thành `.env`:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Mở file `.env` và điền khóa Claude API của bạn vào dòng:
   ```env
   LLM_MODE=anthropic
   ANTHROPIC_API_KEY=sk-ant-api03-...
   ANTHROPIC_MODEL=claude-sonnet-4-6
   ```
   *(Lưu ý: Nếu chưa điền `ANTHROPIC_API_KEY`, hệ thống vẫn tự động chạy trơn tru ở chế độ kiểm thử tất định và hiển thị nhãn công khai `mock[SIMULATED_MODE]` trên giao diện đúng quy định Trang 2 Đề bài).*

### Bước 3: Khởi tạo / Reset Cơ sở dữ liệu Mẫu (`seed` & `reset`)
```powershell
python scripts/seed_db.py --reset
```
Lệnh trên tạo mới file `data/abt_rd_service_desk.sqlite3` gồm **7 tài khoản demo**, **14 chính sách ISO/SLA**, **18 tài sản phòng Lab** và **64 ticket mẫu**.

### Bước 4: Khởi chạy Web Server & Giao diện Quản trị
Cách 1 (Click đúp trên Windows): Chạy file `CHAY_UNG_DUNG_DO_AN.bat`.

Cách 2 (Dòng lệnh chuẩn):
```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
Sau đó mở trình duyệt tại: **http://127.0.0.1:8000** (Tài liệu Swagger OpenAPI tự động có tại `http://127.0.0.1:8000/docs`).

---

## 4. Danh sách 7 Tài khoản Demo (Mật khẩu chung: `abt2026`)

| Mã NV | Tên đăng nhập | Họ và tên | Vai trò Backend (`role`) | Chuyên môn / Quyền hạn |
|---|---|---|---|---|
| `NV-ABT-01` | `bao_tp` | Nguyễn Quốc Bảo | **`APPROVER`** | Trưởng phòng R&D — Quyền phê duyệt / từ chối tại Approval Gate |
| `NV-ABT-03` | `quan_sp` | Nguyễn Minh Quân | **`SUPPORT`** | Điều phối R&D Ops — Thực thi cấp thiết bị & quyền NAS |
| `NV-ABT-05` | `phai_sp` | Huỳnh Thiện Phải | **`SUPPORT`** | Điều phối Nguyên liệu & LIMS — Thực thi xuất kho Enzyme & phần mềm |
| `NV-ABT-02` | `chi_rd` | Mai Hoàng Khánh Chi | **`REQUESTER`** | Nghiên cứu viên Kit PCR/qPCR (Chỉ xem được ticket của chính mình) |
| `NV-ABT-04` | `hung_rd` | Trương Gia Hưng | **`REQUESTER`** | Nghiên cứu viên Kit Sinh hóa (Chỉ xem được ticket của chính mình) |
| `NV-ABT-06` | `anh_rd` | Nguyễn Thị Hồng Ánh | **`REQUESTER`** | Nghiên cứu viên Kit RT-qPCR (Chỉ xem được ticket của chính mình) |
| `NV-ABT-07` | `ngan_rd` | Nguyễn Ngọc Kim Ngân | **`REQUESTER`** | Chuyên viên Thẩm định IVD (Chỉ xem được ticket của chính mình) |

---

## 5. Chạy Bộ Đánh giá Tự động 40 Test Cases (`eval/`)

```powershell
# Chạy theo cấu hình hiện tại trong .env:
python scripts/run_eval.py

# Hoặc ép chạy chế độ kiểm thử tất định offline:
python scripts/run_eval.py --mode mock

# Hoặc ép chạy trực tiếp với Claude API thật (cần có ANTHROPIC_API_KEY trong .env):
python scripts/run_eval.py --mode anthropic
```
Kết quả đầu ra được ghi tự động vào thư mục `eval/`:
- `eval/results_40_cases.csv` & `eval/results_summary.json` (Thực đo trực tiếp trên `claude-sonnet-4-6`: **100% pass** trên 30 ca test độc lập, **100% pass** trên 5 ca bảo mật và **100% pass** trên 5 ca lỗi & phục hồi so với **15.0%** của Baseline đơn lẻ).
- `eval/traces_redacted.jsonl` (Nhật ký gọi công cụ và chuyển trạng thái đã qua bộ lọc ẩn thông tin nhạy cảm).
