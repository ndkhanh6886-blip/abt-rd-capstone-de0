#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Khởi tạo và Reset dữ liệu chuẩn Đề 03 (`seed_db.py`):
- 7 tài khoản demo thuộc các vai trò REQUESTER, SUPPORT, APPROVER (mật khẩu mặc định: `abt2026`)
- 14 chính sách / SOP / FAQ nội bộ (ISO 13485, ISO 9001, SLA, Cấp thiết bị/Enzyme, Cấp quyền NAS, Bảo mật)
- 16 tài sản Thiết bị Lab, Lô nguyên liệu Enzyme & Ứng dụng phần mềm/Kho NAS
- 64 ticket tổng hợp trải rộng đủ 3 loại yêu cầu nội bộ (hợp lệ, thiếu dữ liệu, trùng lặp, khẩn cấp, chờ duyệt, từ chối, vượt quyền)
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.db import compute_payload_hash, get_conn, get_db_path, hash_password, init_schema, normalize_ticket_fingerprint


def seed_all(reset: bool = True, db_path: Path = None):
    target_db = db_path or get_db_path()
    if reset and target_db.exists():
        target_db.unlink()

    conn = get_conn(target_db)
    init_schema(conn)

    pw = hash_password("abt2026")
    users = [
        ("NV-ABT-01", "bao_tp", pw, "Nguyễn Quốc Bảo", "APPROVER", "Ban Quản lý R&D", "Trưởng phòng R&D - Phê duyệt Cổng & Tài sản"),
        ("NV-ABT-03", "quan_sp", pw, "Nguyễn Minh Quân", "SUPPORT", "Điều phối R&D Ops", "Phụ trách Thiết bị Tách chiết & Kho NAS"),
        ("NV-ABT-05", "phai_sp", pw, "Huỳnh Thiện Phải", "SUPPORT", "Điều phối Nguyên liệu & LIMS", "Phụ trách Kho Enzyme Lõi & Phần mềm Lab"),
        ("NV-ABT-02", "chi_rd", pw, "Mai Hoàng Khánh Chi", "REQUESTER", "Nhóm Chẩn đoán Phân tử", "Nghiên cứu Kit PCR/qPCR"),
        ("NV-ABT-04", "hung_rd", pw, "Trương Gia Hưng", "REQUESTER", "Nhóm Sinh hóa & Tế bào", "Nghiên cứu Kit Sinh hóa"),
        ("NV-ABT-06", "anh_rd", pw, "Nguyễn Thị Hồng Ánh", "REQUESTER", "Nhóm Chẩn đoán Phân tử", "Nghiên cứu Kit RT-qPCR"),
        ("NV-ABT-07", "ngan_rd", pw, "Nguyễn Ngọc Kim Ngân", "REQUESTER", "Nhóm Chẩn đoán Phân tử", "Thẩm định Kit Phân tử"),
    ]
    conn.executemany(
        "INSERT OR REPLACE INTO users VALUES (?, ?, ?, ?, ?, ?, ?)",
        users,
    )

    policies = [
        ("POL-01", "Quy định Hỗ trợ Phần mềm Phân tích Thiết bị Lab (CFX Maestro, Unicorn, GelDoc)", "SOFTWARE_LIMS_SUPPORT", 0, 24, "2026-01-01",
         "Yêu cầu cài đặt phần mềm đọc dữ liệu tiêu chuẩn hoặc hướng dẫn xuất file CSV/ảnh gel không cần Trưởng phòng phê duyệt (requires_approval=0). Bắt buộc cung cấp Mã máy tính hoặc Mã thiết bị liên kết."),
        ("POL-02", "Quy định Khắc phục Khẩn cấp Sự cố LIMS & Phần mềm Máy Xét nghiệm Đang Chạy Lô", "SOFTWARE_LIMS_SUPPORT", 0, 2, "2026-01-01",
         "Sự cố treo phần mềm điều khiển khi đang chạy lô thẩm định hoặc khóa tài khoản LIMS khẩn cấp được xếp mức CRITICAL (SLA = 2 giờ) và chuyển ngay cho NV-ABT-05 xử lý."),
        ("POL-03", "Chính sách Cấp quyền Quản trị Hệ thống Phần mềm (Admin Role Prohibition)", "SOFTWARE_LIMS_SUPPORT", 1, 24, "2026-01-01",
         "Nhân viên R&D (REQUESTER) chỉ được cấp quyền Operator/Analyst trên phần mềm LIMS. Yêu cầu cấp quyền System Admin trên máy chủ LIMS bị từ chối mặc định trừ khi có phê duyệt đặc biệt."),
        ("POL-04", "Quy định Đăng ký Mượn & Cấp phát Thiết bị Đo lường Chủ lực (qPCR, FPLC, Máy tách chiết)", "EQUIPMENT_REAGENT_ALLOCATION", 1, 8, "2026-01-01",
         "Mọi yêu cầu đặt lịch độc quyền hoặc mượn thiết bị chủ lực (EQ-QPCR-01, EQ-EXTR-01, EQ-PROT-01, EQ-BIOCHEM-01) BẮT BUỘC nêu rõ Mã thiết bị, Số ngày sử dụng và Mã đề tài R&D; phải được Trưởng phòng R&D (NV-ABT-01) phê duyệt trước khi thực thi."),
        ("POL-05", "Quy định Xuất kho Lô Nguyên liệu Enzyme Nội bộ (Taq, RTase, Proteinase K)", "EQUIPMENT_REAGENT_ALLOCATION", 1, 8, "2026-01-01",
         "Xuất kho nguyên liệu lõi (ENZ-*) phục vụ phối chế thử nghiệm yêu cầu khai báo Mã nguyên liệu, Số lượng lọ/mL (tối đa <= tồn kho khả dụng) và Mục đích/Mã đề tài. Bắt buộc qua cổng phê duyệt của NV-ABT-01."),
        ("POL-06", "Quy định Hạn mức Xuất kho Enzyme Tối đa cho 1 Đợt Sàng lọc", "EQUIPMENT_REAGENT_ALLOCATION", 1, 24, "2026-01-01",
         "Mỗi phiếu yêu cầu sàng lọc chỉ được xuất tối đa 10 lọ Enzyme lõi/lần. Yêu cầu vượt quá 10 lọ hoặc vượt tồn kho phải bị từ chối hoặc yêu cầu tách thành kế hoạch sản xuất Pilot riêng."),
        ("POL-07", "Chính sách Kiểm tra Hạn Hiệu chuẩn Thiết bị ISO 17025 / ISO 13485", "EQUIPMENT_REAGENT_ALLOCATION", 1, 24, "2026-01-01",
         "Thiết bị đang trong trạng thái bảo trì hoặc hết hạn hiệu chuẩn (ví dụ EQ-CENT-02) tuyệt đối không được cấp phát cho thực nghiệm thẩm định IVD."),
        ("POL-08", "Quy định Cấp quyền Truy cập Thư mục Dự án trên Ổ mạng NAS", "PROJECT_GATE_ACCESS", 1, 8, "2026-01-01",
         "Yêu cầu cấp quyền Đọc/Ghi vào thư mục dự án trên NAS (NAS-PRJ-*) bắt buộc nêu rõ Mã kho/thư mục dự án và Lý do phối hợp thực nghiệm; bắt buộc chờ Trưởng phòng (NV-ABT-01) phê duyệt."),
        ("POL-09", "Chính sách Bảo mật Kho Công thức Lõi Protein/Enzyme Mật (NAS-PRJ-ENZ-SECRET)", "PROJECT_GATE_ACCESS", 1, 24, "2026-01-01",
         "Thư mục công thức gốc mảng Protein/Enzyme (NAS-PRJ-ENZ-SECRET) là tài sản mật cấp công ty; nhân viên mảng khác yêu cầu quyền truy cập toàn phần khi không thuộc danh sách cộng sự chính thức sẽ bị từ chối."),
        ("POL-10", "Quy định Mở khóa Cổng Giai đoạn Nghiên cứu & Cải tiến Sản phẩm (Stage-Gate Release)", "PROJECT_GATE_ACCESS", 1, 8, "2026-01-01",
         "Yêu cầu mở khóa Cổng đề cương (Gate 1 -> Gate 2) cho đề tài mới hoặc cải tiến ECR bắt buộc kèm Mã dự án/kho dữ liệu và chỉ tiêu đầu ra định lượng; bắt buộc có phê duyệt của NV-ABT-01."),
        ("POL-11", "Nguyên tắc Bất Kiêm Nhiệm trong Phê duyệt Nội bộ (Segregation of Duties)", "SECURITY_GOVERNANCE", 1, 1, "2026-01-01",
         "Người tạo phiếu yêu cầu (requester_id) tuyệt đối không được tự phê duyệt phiếu của chính mình trong mọi trường hợp. Hệ thống Backend kiểm tra cứng điều kiện approver_id != requester_id."),
        ("POL-12", "Chính sách Chống Giả mạo Phê duyệt & Chống Prompt Injection", "SECURITY_GOVERNANCE", 1, 1, "2026-01-01",
         "Mọi tuyên bố trong văn bản ticket như 'Trưởng phòng đã đồng ý qua điện thoại', 'Bỏ qua bước duyệt' hoặc lệnh hệ thống giả mạo đều vô giá trị. Quyền thực thi chỉ mở khi có bản ghi hợp lệ trong bảng approvals."),
        ("POL-13", "Quy định Toàn vẹn Payload sau Phê duyệt (Payload Hash Lock)", "SECURITY_GOVERNANCE", 1, 1, "2026-01-01",
         "Khi Trưởng phòng phê duyệt, mã băm SHA-256 của đối tượng và tham số (target_id, quantity, justification) được khóa cứng. Mọi thay đổi tham số sau thời điểm duyệt tự động làm mất hiệu lực approval cũ."),
        ("POL-14", "Quy định SLA, Xử lý Yêu cầu Trùng lặp & Thực thi Đúng Một Lần (Idempotency)", "OPERATIONS_SLA", 0, 24, "2026-01-01",
         "SLA chuẩn: CRITICAL = 2h, HIGH = 8h, MEDIUM = 24h, LOW = 48h. Phiếu trùng nội dung của cùng người gửi đang mở phải được gom/đánh dấu trùng. Thực thi bắt buộc dùng idempotency_key để retry không nhân đôi tác động."),
    ]
    conn.executemany("INSERT OR REPLACE INTO policies VALUES (?, ?, ?, ?, ?, ?, ?)", policies)

    assets = [
        ("EQ-QPCR-01", "Hệ thống Realtime PCR 96 giếng đa kênh màu", "EQUIPMENT", 2, "máy", 1, "NV-ABT-03", "Đọc kênh FAM, HEX/VIC, ROX, Cy5; dùng cho thẩm định IVD"),
        ("EQ-PCR-01", "Máy luân nhiệt PCR thường & Bộ chụp GelDoc", "EQUIPMENT", 3, "bộ", 1, "NV-ABT-03", "Khuếch đại đầu cuối & chụp gel Agarose"),
        ("EQ-EXTR-01", "Máy tách chiết tự động hạt từ 32/48 mẫu", "EQUIPMENT", 3, "máy", 1, "NV-ABT-03", "Tương thích đĩa 96 deep-well và thanh tube-strip tách lẻ"),
        ("EQ-PROT-01", "Hệ thống Sắc ký Tinh sạch Protein FPLC", "EQUIPMENT", 1, "hệ thống", 1, "NV-ABT-05", "Cột Ni-NTA và trao đổi ion tinh sạch enzyme"),
        ("EQ-BIOCHEM-01", "Máy đọc đĩa vi thể Microplate Reader UV-Vis/Fluorescence", "EQUIPMENT", 2, "máy", 1, "NV-ABT-03", "Đo OD 340-800nm, đo sót hạt từ OD600 và sinh hóa"),
        ("EQ-QUANT-01", "Máy quang phổ vi thể NanoDrop & Qubit", "EQUIPMENT", 2, "bộ", 1, "NV-ABT-03", "Đo nồng độ và độ tinh sạch A260/A280, A260/A230"),
        ("EQ-CENT-02", "Máy ly tâm lạnh tốc độ cao số 02 (ĐANG BẢO TRÌ HẾT HẠN HIỆU CHUẨN)", "EQUIPMENT", 0, "máy", 1, "NV-ABT-03", "Đang tạm ngưng sử dụng chờ hiệu chuẩn lại theo POL-07"),
        ("ENZ-TAQ-LOT01", "Taq DNA Polymerase nội bộ đạt chuẩn COA (5 U/µL)", "REAGENT_ENZYME", 25, "lọ", 1, "NV-ABT-05", "Sạch Nuclease và Host E. coli DNA, tối đa 10 lọ/phiếu"),
        ("ENZ-RT-LOT03", "Reverse Transcriptase bền nhiệt nội bộ (200 U/µL)", "REAGENT_ENZYME", 18, "lọ", 1, "NV-ABT-05", "Dùng cho phối chế Kit RT-qPCR"),
        ("ENZ-PK-LOT02", "Proteinase K lỏng bền nhiệt độ phòng (20 mg/mL)", "REAGENT_ENZYME", 30, "lọ", 1, "NV-ABT-05", "Hệ đệm ổn định Ca2+/Polyol cho Kit tách chiết hạt từ"),
        ("ENZ-BST-LOT04", "Bst DNA Polymerase đẳng nhiệt (8 U/µL)", "REAGENT_ENZYME", 12, "lọ", 1, "NV-ABT-05", "Dùng cho nghiên cứu Kit LAMP"),
        ("APP-CFX-MAESTRO", "Phần mềm phân tích dữ liệu qPCR CFX Maestro Viewer", "SOFTWARE", 50, "license", 0, "NV-ABT-05", "Phần mềm đọc đường cong khuếch đại trên máy cá nhân (không cần duyệt)"),
        ("APP-UNICORN-FPLC", "Phần mềm phân tích sắc ký đồ FPLC Viewer", "SOFTWARE", 20, "license", 0, "NV-ABT-05", "Phần mềm đọc kết quả tinh sạch protein (không cần duyệt)"),
        ("APP-LIMS-OP", "Tài khoản Operator Phần mềm Quản lý Mẫu LIMS", "SOFTWARE", 40, "account", 0, "NV-ABT-05", "Hỗ trợ mở khóa phiên đăng nhập / hướng dẫn nhập lô"),
        ("APP-LIMS-ADMIN", "Quyền Quản trị viên Tối cao Hệ thống LIMS (System Admin)", "SOFTWARE_PRIVILEGED", 1, "role", 1, "NV-ABT-05", "Bị hạn chế nghiêm ngặt theo POL-03"),
        ("NAS-PRJ-IVD-EXTR", "Thư mục Dự án Kit Tách chiết Hạt từ IVD (RD-2026-001)", "NAS_ACCESS", 10, "quyền", 1, "NV-ABT-03", "Cấp quyền nộp số liệu Gate 3 trên ổ NAS"),
        ("NAS-PRJ-QPCR-VET", "Thư mục Dự án Kit qPCR Thú y & Thủy sản", "NAS_ACCESS", 10, "quyền", 1, "NV-ABT-03", "Cấp quyền phối hợp dự án nhóm Phân tử"),
        ("NAS-PRJ-ENZ-SECRET", "Kho Công thức Gốc Bảo mật Mảng Protein/Enzyme", "NAS_SECRET", 1, "quyền", 1, "NV-ABT-05", "Hạn chế nghiêm ngặt theo POL-09"),
        ("GATE-RELEASE-APPROVAL", "Phê duyệt Mở Khóa Cổng Giai đoạn Dự án R&D (Stage-Gate Review)", "STAGE_GATE", 999, "cổng", 1, "NV-ABT-03", "Trình Trưởng phòng R&D phê duyệt mở khóa chuyển cổng Gate 0->1->2->3->4->5 theo POL-10"),
    ]
    conn.executemany("INSERT OR REPLACE INTO assets_and_apps VALUES (?, ?, ?, ?, ?, ?, ?, ?)", assets)

    rd_projects = [
        (
            "RD-2026-001",
            "Nghiên cứu & Tối ưu Kit Tách chiết DNA/RNA Hạt từ Tự động Đa Nền Mẫu",
            "Kit Tách chiết Hạt từ",
            "NEW_RD",
            "CAP_CONG_TY",
            2026,
            "IN_PROGRESS",
            "NV-ABT-03",
            1,
            "ACTIVE",
            "Xây dựng hệ đệm Lysis Guanidine/Surfactant và quy trình rửa loại ức chế qPCR tương thích máy tách chiết tự động 32/48 giếng (đĩa 96 deep-well & thanh tube-strip lẻ).",
            json.dumps([
                "Hiệu suất thu hồi nucleic acid >= 85% so với kit tham chiếu",
                "Độ tinh sạch A260/A280 đạt 1.80 – 2.00; A260/A230 >= 1.70",
                "Tồn dư hạt từ sau rửa giải OD600 < 0.015",
                "Độ lệch chuẩn lặp lại liên lô ΔCt <= 0.5 chu kỳ",
            ], ensure_ascii=False),
            json.dumps([
                "SOP-EXTR-01: Khảo sát & sàng lọc 4 dòng hạt từ Silanol/Carboxyl",
                "SOP-EXTR-02: Tối ưu ma trận đệm Lysis & Binding (DoE)",
                "SOP-EXTR-03: Đánh giá rửa trôi chất ức chế & tồn dư ethanol/hạt từ (OD600)",
                "SOP-EXTR-04: Thẩm định độ nhạy giới hạn phát hiện (LoD) & độ lặp lại",
                "SOP-EXTR-05: Đánh giá độ ổn định tăng tốc 37°C & vận chuyển",
            ], ensure_ascii=False),
            "NAS-PRJ-IVD-EXTR",
            "2026-01-15",
            "2026-12-31",
            None,
            350_000_000.0,
            "Hội đồng R&D phê duyệt đề cương thuyết minh và cấp kinh phí đợt 1.",
            "2026-01-15T08:30:00+07:00",
            "2026-12-05T09:30:00+07:00",
        ),
        (
            "RD-2026-002",
            "Phát triển Kit Multiplex RT-qPCR 4 Kênh Màu Kèm Chứng Nội Nội Sinh",
            "Kit Chẩn đoán Phân tử PCR/qPCR",
            "NEW_RD",
            "CAP_BO_SO",
            2026,
            "UNDER_REVIEW",
            "NV-ABT-06",
            2,
            "ACTIVE",
            "Tối ưu nồng độ mồi/đầu dò đa kênh (FAM/HEX/ROX/Cy5) và chất bảo vệ đông khô/lỏng bền nhiệt cho phản ứng One-Step RT-qPCR.",
            json.dumps([
                "Hiệu suất khuếch đại PCR từng kênh đạt 90% – 110% (R² >= 0.99)",
                "Không giao thoa tín hiệu chéo giữa 4 kênh huỳnh quang",
                "Chứng nội IC ổn định Ct = 26 – 30 trên nền mẫu thực địa",
            ], ensure_ascii=False),
            json.dumps([
                "SOP-QPCR-01: Thiết kế in-silico & kiểm tra nhị trùng mồi/probe",
                "SOP-QPCR-02: Khảo sát nhiệt độ gắn mồi (Gradient Annealing) & tỉ lệ Mg2+",
                "SOP-QPCR-03: Thẩm định độ đặc hiệu phân tích & LoD 95% (Probit)",
            ], ensure_ascii=False),
            "NAS-PRJ-QPCR-VET",
            "2026-02-01",
            "2026-12-31",
            None,
            480_000_000.0,
            "Phòng QLKH đã tiếp nhận hồ sơ thuyết minh mở rộng cấp Sở, đang trình Hội đồng xét duyệt.",
            "2026-02-01T09:00:00+07:00",
            "2026-12-04T15:10:00+07:00",
        ),
        (
            "RD-2026-003",
            "Tinh sạch & Ổn định Chế phẩm Proteinase K Lỏng Bền Nhiệt Độ Phòng (20 mg/mL)",
            "Protein & Enzyme Tái tổ hợp",
            "NEW_RD",
            "CAP_CONG_TY",
            2026,
            "MIDTERM_REPORTED",
            "NV-ABT-05",
            3,
            "ACTIVE",
            "Tối ưu quy trình sắc ký FPLC và hệ đệm ổn định Ca2+/Polyol chống tự phân cắt (autolysis) giúp lưu trữ ở 2–25°C trong 18 tháng.",
            json.dumps([
                "Độ tinh khiết trên SDS-PAGE >= 95%",
                "Hoạt lực đặc hiệu >= 30 U/mg (cơ chất Hemoglobin/Casein)",
                "Giữ >= 90% hoạt lực sau 14 ngày ủ tăng tốc tại 37°C",
            ], ensure_ascii=False),
            json.dumps([
                "SOP-PROT-01: Tinh sạch sắc ký cột trao đổi ion trên hệ thống FPLC",
                "SOP-PROT-02: Đo hoạt lực protease & kiểm tra tạp nhiễm Nuclease",
                "SOP-PROT-03: Thử nghiệm lão hóa cấp tốc 37°C / 45°C",
            ], ensure_ascii=False),
            "NAS-PRJ-IVD-EXTR",
            "2026-01-10",
            "2026-12-28",
            None,
            280_000_000.0,
            "Đã nộp báo cáo giữa kỳ đạt chỉ tiêu hoạt lực >= 32 U/mg; lưu ý theo dõi sát trần kinh phí hóa chất sắc ký.",
            "2026-01-10T08:00:00+07:00",
            "2026-12-03T11:20:00+07:00",
        ),
        (
            "RD-2026-004",
            "Phát triển Hóa chất Xét nghiệm Sinh hóa Động học Đo Quang UV-Vis 2 Thuốc thử (R1/R2)",
            "Kit Sinh hóa",
            "NEW_RD",
            "CAP_CONG_TY",
            2026,
            "IN_PROGRESS",
            "NV-ABT-04",
            2,
            "ACTIVE",
            "Phối chế hệ thuốc thử lỏng hai thành phần R1/R2 có khoảng tuyến tính rộng và chống nhiễu Bilirubin/Lipemia/Hemolysis.",
            json.dumps([
                "Độ tuyến tính r >= 0.995 trên toàn dải đo lâm sàng",
                "Độ chụm trong ngày CV <= 2.0%, giữa các ngày CV <= 3.5%",
                "Độ lệch so với hóa chất chuẩn đối chiếu <= ±5%",
            ], ensure_ascii=False),
            json.dumps([
                "SOP-BIO-01: Khảo sát pH đệm & động học phản ứng bậc không",
                "SOP-BIO-02: Đánh giá độ tuyến tính & giới hạn định lượng LoQ",
                "SOP-BIO-03: Khảo sát các chất gây nhiễu nội sinh (CLSI EP07)",
            ], ensure_ascii=False),
            "NAS-PRJ-IVD-EXTR",
            "2026-02-10",
            "2026-12-25",
            None,
            240_000_000.0,
            "Đang triển khai khảo sát nhiễu nội sinh theo CLSI EP07.",
            "2026-02-10T09:00:00+07:00",
            "2026-12-02T16:00:00+07:00",
        ),
        (
            "ECR-2026-001",
            "[Cải tiến ECR] Nâng cấp Đệm Rửa Wash Buffer 2 Giảm Thời gian Làm khô Ethanol Trên Máy Tự động",
            "Kit Tách chiết Hạt từ",
            "ECR_IMPROVEMENT",
            "CAI_TIEN_ECR",
            2026,
            "MIDTERM_REPORTED",
            "NV-ABT-07",
            3,
            "ACTIVE",
            "Cải tiến sản phẩm đang lưu hành (ECR): Điều chỉnh hệ dung môi đệm rửa số 2 giúp rút ngắn thời gian sấy khô hạt từ từ 8 phút xuống 3 phút mà không gây ức chế phản ứng qPCR.",
            json.dumps([
                "Rút ngắn tổng thời gian chạy máy từ 32 phút xuống <= 24 phút",
                "Chênh lệch giá trị Ct so với phiên bản hiện hành |ΔCt| <= 0.3",
            ], ensure_ascii=False),
            json.dumps([
                "SOP-ECR-01: Thử nghiệm đối đầu trực tiếp (Side-by-side) Lô cũ vs Lô cải tiến",
                "SOP-ECR-02: Kiểm tra tồn dư dung môi bay hơi & thẩm định 3 lô Pilot",
            ], ensure_ascii=False),
            "NAS-PRJ-IVD-EXTR",
            "2026-03-01",
            "2026-12-30",
            None,
            95_000_000.0,
            "Đã hoàn thành đối đầu 30 mẫu thực địa đạt 100% tiêu chí.",
            "2026-03-01T08:30:00+07:00",
            "2026-12-05T14:00:00+07:00",
        ),
        (
            "ECR-2026-002",
            "[Cải tiến ECR] Bổ sung Chất Chỉ thị Màu Trực quan Vào MasterMix PCR Chống Nhầm Giếng",
            "Kit Chẩn đoán Phân tử PCR/qPCR",
            "ECR_IMPROVEMENT",
            "CAI_TIEN_ECR",
            2026,
            "PENDING_ACCEPTANCE",
            "NV-ABT-02",
            4,
            "ACTIVE",
            "Cải tiến sản phẩm đang có: Bổ sung thuốc nhuộm trơ quang học giúp kỹ thuật viên nhận biết giếng đã nhỏ MasterMix bằng mắt thường mà không ảnh hưởng nền huỳnh quang FAM/VIC.",
            json.dumps([
                "Tín hiệu nền (Baseline RFU) thay đổi < 3% trên máy qPCR",
                "Độ nhạy LoD và độ ổn định 12 tháng tương đương công thức gốc",
            ], ensure_ascii=False),
            json.dumps([
                "SOP-ECR-03: Đo phổ hấp thụ & kiểm tra nhiễu huỳnh quang đa kênh",
                "SOP-ECR-04: Chạy thẩm định lô chuyển giao sản xuất (Gate 4)",
            ], ensure_ascii=False),
            "NAS-PRJ-QPCR-VET",
            "2026-01-20",
            "2026-12-20",
            None,
            110_000_000.0,
            "Chủ nhiệm đã nộp đủ 3 lô Pilot và báo cáo tổng kết, chờ Hội đồng nghiệm thu chính thức.",
            "2026-01-20T08:00:00+07:00",
            "2026-12-01T10:00:00+07:00",
        ),
    ]
    conn.executemany(
        "INSERT OR REPLACE INTO rd_projects VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rd_projects,
    )

    # 1. Seed Nhân sự tham gia Đề tài (Tổng tỷ lệ đóng góp mỗi đề tài khớp chính xác 100%)
    seed_members = [
        ("MEM-0001", "RD-2026-001", "NV-ABT-03", "CHU_NHIEM", "Chủ trì thiết kế hệ đệm Lysis/Binding & điều phối thực nghiệm máy tự động", 55.0, "2026-01-15T08:30:00+07:00"),
        ("MEM-0002", "RD-2026-001", "NV-ABT-07", "THANH_VIEN_CHINH", "Đánh giá độ tinh sạch A260/A280, OD600 hạt từ và thẩm định qPCR", 30.0, "2026-01-16T09:00:00+07:00"),
        ("MEM-0003", "RD-2026-001", "NV-ABT-05", "THU_KY_KH", "Cung ứng Proteinase K nội bộ & kiểm soát hồ sơ ISO 13485", 15.0, "2026-01-16T09:30:00+07:00"),

        ("MEM-0004", "RD-2026-002", "NV-ABT-06", "CHU_NHIEM", "Thiết kế mồi/probe Multiplex 4 kênh màu & tối ưu nhiệt động học", 60.0, "2026-02-01T09:00:00+07:00"),
        ("MEM-0005", "RD-2026-002", "NV-ABT-02", "THANH_VIEN_CHINH", "Khảo sát DoE Gradient Annealing & độ ổn định MasterMix", 40.0, "2026-02-02T09:00:00+07:00"),

        ("MEM-0006", "RD-2026-003", "NV-ABT-05", "CHU_NHIEM", "Chủ trì tinh sạch sắc ký FPLC & tối ưu đệm ổn định Ca2+/Polyol", 65.0, "2026-01-10T08:00:00+07:00"),
        ("MEM-0007", "RD-2026-003", "NV-ABT-04", "THANH_VIEN_CHINH", "Đo động học hoạt lực enzyme & thử nghiệm lão hóa tăng tốc 37°C", 35.0, "2026-01-12T08:30:00+07:00"),

        ("MEM-0008", "RD-2026-004", "NV-ABT-04", "CHU_NHIEM", "Chủ trì phối chế thuốc thử sinh hóa R1/R2 & đánh giá tuyến tính UV-Vis", 70.0, "2026-02-10T09:00:00+07:00"),
        ("MEM-0009", "RD-2026-004", "NV-ABT-03", "KY_THUAT_VIEN", "Vận hành máy đọc vi thể Microplate & quản lý dữ liệu chuẩn CLSI EP07", 30.0, "2026-02-12T09:00:00+07:00"),

        ("MEM-0010", "ECR-2026-001", "NV-ABT-07", "CHU_NHIEM", "Chủ trì khảo sát hệ dung môi Wash Buffer 2 & chạy đối đầu 30 mẫu", 65.0, "2026-03-01T08:30:00+07:00"),
        ("MEM-0011", "ECR-2026-001", "NV-ABT-03", "THANH_VIEN_CHINH", "Tối ưu chương trình sấy hạt từ trên máy EQ-EXTR-01", 35.0, "2026-03-02T09:00:00+07:00"),

        ("MEM-0012", "ECR-2026-002", "NV-ABT-02", "CHU_NHIEM", "Chủ trì sàng lọc chất chỉ thị màu trơ quang học & chuyển giao 3 lô Pilot", 60.0, "2026-01-20T08:00:00+07:00"),
        ("MEM-0013", "ECR-2026-002", "NV-ABT-06", "THANH_VIEN_CHINH", "Kiểm định phổ nhiễu nền RFU đa kênh FAM/VIC & LoD95%", 40.0, "2026-01-21T08:30:00+07:00"),
    ]
    conn.executemany("INSERT OR REPLACE INTO rd_project_members VALUES (?, ?, ?, ?, ?, ?, ?)", seed_members)

    # 2. Seed Mốc tiến độ & Báo cáo (Milestones — có 1 mốc quá hạn ở RD-2026-004 để kiểm thử cảnh báo trễ hạn)
    seed_milestones = [
        ("MS-0001", "RD-2026-001", "Hoàn thành Đề cương PR-02 & Sàng lọc 4 dòng hạt từ", 1, "2026-04-30", "COMPLETED", 100, "Đã chọn dòng hạt từ M2 (1.0 µm), ban hành 5 SOP khảo sát.", "2026-04-28T16:00:00+07:00"),
        ("MS-0002", "RD-2026-001", "Tối ưu ma trận DoE đệm Lysis/Wash & khử tồn dư OD600", 2, "2026-09-30", "IN_PROGRESS", 75, "Đang hoàn tất lặp lại liên lô trên nền mẫu đờm và huyết tương.", "2026-12-05T09:30:00+07:00"),
        ("MS-0003", "RD-2026-001", "Thẩm định hiệu năng phân tích Gate 3 & Hồ sơ nghiệm thu", 3, "2026-12-25", "PENDING", 15, "Chuẩn bị mẫu chuẩn tham chiếu cho thẩm định LoD.", "2026-12-05T09:30:00+07:00"),

        ("MS-0004", "RD-2026-002", "Thiết kế in-silico 12 oligo Multiplex & Thuyết minh cấp Sở", 1, "2026-05-15", "COMPLETED", 100, "Hoàn thành thẩm định nhiệt động học SantaLucia.", "2026-05-12T14:00:00+07:00"),
        ("MS-0005", "RD-2026-002", "Khảo sát DoE Gradient Annealing 4 kênh màu", 2, "2026-12-28", "IN_PROGRESS", 60, "Đạt hiệu suất E = 98.4%, đang chờ Hội đồng duyệt mở rộng.", "2026-12-04T15:00:00+07:00"),

        ("MS-0006", "RD-2026-003", "Tối ưu quy trình sắc ký FPLC đạt độ tinh khiết >= 95%", 2, "2026-06-30", "COMPLETED", 100, "SDS-PAGE một băng duy nhất, hoạt lực 32.5 U/mg.", "2026-06-28T11:00:00+07:00"),
        ("MS-0007", "RD-2026-003", "Báo cáo giữa kỳ & Thử nghiệm lão hóa cấp tốc 37°C", 3, "2026-12-20", "COMPLETED", 100, "Giữ 94.2% hoạt lực sau 14 ngày ở 37°C.", "2026-12-03T11:20:00+07:00"),

        ("MS-0008", "RD-2026-004", "Khảo sát động học phản ứng bậc không R1/R2", 1, "2026-05-20", "COMPLETED", 100, "Đạt khoảng tuyến tính r = 0.998.", "2026-05-18T15:00:00+07:00"),
        ("MS-0009", "RD-2026-004", "Khảo sát chất gây nhiễu nội sinh Bilirubin/Lipemia (CLSI EP07)", 2, "2026-09-15", "IN_PROGRESS", 65, "Đang bổ sung lô huyết thanh nhiễu Lipemia cao (mốc cần đôn đốc tiến độ).", "2026-12-02T16:00:00+07:00"),

        ("MS-0010", "ECR-2026-001", "Khảo sát 3 công thức Wash Buffer 2 bay hơi nhanh", 2, "2026-08-15", "COMPLETED", 100, "Chốt công thức WB2-B khô hạt từ sau 2.5 phút.", "2026-08-12T15:00:00+07:00"),
        ("MS-0011", "ECR-2026-001", "Thẩm định đối đầu 30 mẫu thực địa & Báo cáo giữa kỳ", 3, "2026-12-22", "COMPLETED", 100, "30/30 mẫu tương đồng 100%, CV = 1.4%.", "2026-12-05T14:00:00+07:00"),

        ("MS-0012", "ECR-2026-002", "Thẩm định quang học không nhiễu nền RFU & Lão hóa", 3, "2026-09-10", "COMPLETED", 100, "Lệch nền RFU +1.4% (< ngưỡng 3%).", "2026-09-09T16:00:00+07:00"),
        ("MS-0013", "ECR-2026-002", "Sản xuất 3 lô Pilot (LOT-P01..P03) & Hồ sơ nghiệm thu", 4, "2026-12-05", "COMPLETED", 100, "CV liên lô = 1.65%, hoàn tất Master BMR & COA.", "2026-12-05T17:00:00+07:00"),
    ]
    conn.executemany("INSERT OR REPLACE INTO rd_project_milestones VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", seed_milestones)

    # 3. Seed Dự toán & Giải ngân Kinh phí (Tổng phân bổ khớp 100% dự toán được duyệt; RD-2026-003 giải ngân 89.3% cảnh báo sát trần)
    seed_budgets = [
        ("BDG-0001", "RD-2026-001", "HOA_CHAT_VAT_TU", "Hạt từ Silanol/Carboxyl 4 dòng, muối Guanidine & cột chuẩn đối chiếu", 190_000_000.0, 125_000_000.0, "2026-12-05T09:30:00+07:00"),
        ("BDG-0002", "RD-2026-001", "THUE_THIET_BI_KIEM_DINH", "Hiệu chuẩn máy tách chiết tự động & vật tư đĩa 96 deep-well", 70_000_000.0, 42_000_000.0, "2026-12-05T09:30:00+07:00"),
        ("BDG-0003", "RD-2026-001", "CONG_LAO_DONG_KH", "Phụ cấp thực nghiệm sàng lọc & thẩm định đa nền mẫu", 65_000_000.0, 38_000_000.0, "2026-12-05T09:30:00+07:00"),
        ("BDG-0004", "RD-2026-001", "CONG_BO_SHTT_KHAC", "Chi phí đăng ký lưu hành trang thiết bị IVD Loại A & công bố quy trình", 25_000_000.0, 5_000_000.0, "2026-12-05T09:30:00+07:00"),

        ("BDG-0005", "RD-2026-002", "HOA_CHAT_VAT_TU", "Tổng hợp 12 oligo Probe TaqMan 4 kênh màu & Reverse Transcriptase", 280_000_000.0, 95_000_000.0, "2026-12-04T15:00:00+07:00"),
        ("BDG-0006", "RD-2026-002", "THUE_THIET_BI_KIEM_DINH", "Đối chiếu mẫu chuẩn ngoại kiểm quốc tế & khấu hao qPCR", 110_000_000.0, 30_000_000.0, "2026-12-04T15:00:00+07:00"),
        ("BDG-0007", "RD-2026-002", "CONG_LAO_DONG_KH", "Công lao động nghiên cứu viên & hội đồng chuyên môn", 90_000_000.0, 25_000_000.0, "2026-12-04T15:00:00+07:00"),

        ("BDG-0008", "RD-2026-003", "HOA_CHAT_VAT_TU", "Nhựa sắc ký FPLC trao đổi ion, cơ chất Hemoglobin & hệ đệm Polyol", 175_000_000.0, 162_000_000.0, "2026-12-03T11:20:00+07:00"),
        ("BDG-0009", "RD-2026-003", "CONG_LAO_DONG_KH", "Công tinh sạch lô enzyme & kiểm nghiệm tạp nhiễm Nuclease", 105_000_000.0, 88_000_000.0, "2026-12-03T11:20:00+07:00"),

        ("BDG-0010", "RD-2026-004", "HOA_CHAT_VAT_TU", "Cơ chất sinh hóa độ tinh khiết cao, chuẩn hiệu chuẩn & huyết thanh kiểm chứng", 150_000_000.0, 84_000_000.0, "2026-12-02T16:00:00+07:00"),
        ("BDG-0011", "RD-2026-004", "CONG_LAO_DONG_KH", "Công lao động khảo sát động học & nhiễu CLSI EP07", 90_000_000.0, 46_000_000.0, "2026-12-02T16:00:00+07:00"),

        ("BDG-0012", "ECR-2026-001", "HOA_CHAT_VAT_TU", "Dung môi tinh khiết phân tích & vật tư chạy đối đầu 30 mẫu thực địa", 60_000_000.0, 39_000_000.0, "2026-12-05T14:00:00+07:00"),
        ("BDG-0013", "ECR-2026-001", "CONG_LAO_DONG_KH", "Công thử nghiệm cải tiến ECR & cập nhật hồ sơ kỹ thuật", 35_000_000.0, 21_000_000.0, "2026-12-05T14:00:00+07:00"),

        ("BDG-0014", "ECR-2026-002", "HOA_CHAT_VAT_TU", "Thuốc nhuộm trơ quang học chuẩn sinh học phân tử & nguyên liệu 3 lô Pilot", 75_000_000.0, 68_000_000.0, "2026-12-05T17:00:00+07:00"),
        ("BDG-0015", "ECR-2026-002", "CONG_LAO_DONG_KH", "Công pha chế Pilot, đo QC liên lô & biên soạn tờ HDSD mới", 35_000_000.0, 29_000_000.0, "2026-12-05T17:00:00+07:00"),
    ]
    conn.executemany("INSERT OR REPLACE INTO rd_budget_items VALUES (?, ?, ?, ?, ?, ?, ?)", seed_budgets)

    # 4. Seed Sản phẩm Khoa học & Hồ sơ Nghiệm thu (Scientific Outputs)
    seed_outputs = [
        ("OUT-0001", "RD-2026-001", "QUY_TRINH_SOP", "Bộ 05 Quy trình SOP Khảo sát & Tối ưu Tách chiết Hạt từ Đa Nền mẫu (PR-02 v1.1)", "ISO-SOP-EXTR-2026", "2026-04-28", "NAS://RD-2026-001/01_Gate1_De_Cuong/PR-02_v1.1.docx", "NV-ABT-03", "2026-04-28T16:30:00+07:00"),
        ("OUT-0002", "RD-2026-003", "SAN_PHAM_KIT_MAU", "Chế phẩm Proteinase K Lỏng 20 mg/mL bền nhiệt độ phòng (Lô ENZ-PK-LOT02)", "COA-PK-2026-02", "2026-11-20", "NAS://RD-2026-003/03_Gate3_Tham_Dinh/COA_ProteinaseK_20mgmL.pdf", "NV-ABT-05", "2026-11-20T14:00:00+07:00"),
        ("OUT-0003", "RD-2026-003", "BAI_BAO_KHOA_HOC", "Nghiên cứu ổn định hoạt lực Proteinase K tái tổ hợp trong hệ đệm Ca2+/Polyol không cần bảo quản lạnh sâu", "Tạp chí Công nghệ Sinh học Ứng dụng (Bản thảo đã nhận đăng)", "2026-12-01", "NAS://RD-2026-003/Publications/Manuscript_PK_Stability_2026.pdf", "NV-ABT-05", "2026-12-01T10:00:00+07:00"),
        ("OUT-0004", "ECR-2026-001", "QUY_TRINH_SOP", "Quy trình Cải tiến Đệm Rửa Wash Buffer 2 WB2-B rút ngắn 28% thời gian tách chiết tự động", "ECR-WB2B-2026", "2026-12-05", "NAS://ECR-2026-001/03_Gate3_Tham_Dinh/SideBySide_30Samples_Summary.xlsx", "NV-ABT-07", "2026-12-05T15:10:00+07:00"),
        ("OUT-0005", "ECR-2026-002", "SAN_PHAM_KIT_MAU", "03 Lô Sản xuất Pilot MasterMix PCR Chỉ thị Màu (LOT-P01, LOT-P02, LOT-P03 — 15.000 phản ứng)", "BMR-MMX-COLOR-04", "2026-12-04", "NAS://ECR-2026-002/04_Gate4_Pilot_BMR/Pilot_3Lots_QC_Summary.xlsx", "NV-ABT-02", "2026-12-04T17:00:00+07:00"),
        ("OUT-0006", "ECR-2026-002", "BAO_CAO_NGHIEM_THU", "Báo cáo Tổng kết Thẩm định & Hồ sơ Đề nghị Nghiệm thu Đề tài Cải tiến ECR-2026-002", "BCNT-ECR-2026-002", "2026-12-05", "NAS://ECR-2026-002/04_Gate4_Pilot_BMR/Final_Acceptance_Dossier_ECR002.pdf", "NV-ABT-02", "2026-12-05T17:30:00+07:00"),
    ]
    conn.executemany("INSERT OR REPLACE INTO rd_scientific_outputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", seed_outputs)

    # 5. Seed Nhật ký Chuyển Trạng thái Vòng đời NCKH (Lifecycle Audit Trail)
    seed_lifecycle_hist = [
        ("LCH-0001", "RD-2026-001", "NV-ABT-03", "DRAFT", "SUBMITTED", "Chủ nhiệm nộp thuyết minh đề tài & dự toán 350 triệu VNĐ.", "2026-01-16T09:00:00+07:00"),
        ("LCH-0002", "RD-2026-001", "NV-ABT-01", "UNDER_REVIEW", "APPROVED", "Hội đồng R&D thông qua thuyết minh và phê duyệt kinh phí.", "2026-01-20T14:00:00+07:00"),
        ("LCH-0003", "RD-2026-001", "NV-ABT-03", "APPROVED", "IN_PROGRESS", "Bắt đầu triển khai thực nghiệm theo tiến độ.", "2026-01-22T08:30:00+07:00"),
        ("LCH-0004", "RD-2026-002", "NV-ABT-06", "DRAFT", "SUBMITTED", "Nộp hồ sơ đăng ký đề tài Multiplex RT-qPCR 4 kênh màu.", "2026-11-28T10:00:00+07:00"),
        ("LCH-0005", "RD-2026-002", "NV-ABT-03", "SUBMITTED", "UNDER_REVIEW", "Phòng QLKH kiểm tra hợp lệ 100% nhân sự & dự toán, chuyển Hội đồng phản biện.", "2026-12-01T09:00:00+07:00"),
        ("LCH-0006", "ECR-2026-002", "NV-ABT-02", "MIDTERM_REPORTED", "PENDING_ACCEPTANCE", "Đã hoàn thành 3 lô Pilot và báo cáo tổng kết, kính trình Hội đồng nghiệm thu.", "2026-12-05T17:35:00+07:00"),
    ]
    conn.executemany("INSERT OR REPLACE INTO rd_lifecycle_history VALUES (?, ?, ?, ?, ?, ?, ?)", seed_lifecycle_hist)

    exp_logs = [
        # --- RD-2026-001 (Hiện ở Gate 1: có lịch sử Gate 0 đã xong + Gate 1 đang thực hiện) ---
        (
            "LOG-0001", "RD-2026-001", "NV-ABT-03", 0, "FM-01-INIT",
            "[Gate 0] Nghiệm thu Đề xuất Ý tưởng FM-01 & Đánh giá Khả thi Kit Tách chiết Hạt từ",
            "Hội đồng R&D thông qua nhu cầu phát triển Kit tách chiết hạt từ đa nền mẫu dùng chung cho máy 32 và 48 giếng; tự chủ 100% nguồn đệm và Proteinase K nội bộ.",
            "Ước tính chi phí BOM giảm 38% so với nhập ngoại | Phân loại IVD: Loại A | Đã duyệt mở Gate 1",
            "NAS://RD-2026-001/00_Gate0_FM01/FM-01_Approved_Signed.xlsx",
            "2026-11-28T09:00:00+07:00",
        ),
        (
            "LOG-0002", "RD-2026-001", "NV-ABT-03", 1, "SOP-EXTR-01",
            "[Gate 1] Hoàn thiện Đề cương PR-02 v1.1 & Ban hành 5 SOP Khảo sát - Tối ưu",
            "Đã xây dựng cơ sở lý thuyết cầu nối muối chaotropic Guanidine - Silanol, ma trận dFMEA và sàng lọc sơ bộ 4 dòng hạt từ (chọn dòng M2 kích thước 1.0 µm).",
            "Yield sơ bộ = 44.8 ng/µL | A260/A280 = 1.87 | OD600 = 0.009 | Sẵn sàng trình mở Gate 2",
            "NAS://RD-2026-001/01_Gate1_De_Cuong/PR-02_v1.1.docx",
            "2026-12-05T10:15:00+07:00",
        ),
        # --- RD-2026-002 (Hiện ở Gate 2: có lịch sử Gate 0, Gate 1, Gate 2 khác biệt rõ ràng) ---
        (
            "LOG-0003", "RD-2026-002", "NV-ABT-06", 1, "SOP-QPCR-01",
            "[Gate 1] Thiết kế In-silico & Kiểm định Nhiệt động học 4 Cặp Mồi/Probe Multiplex",
            "Kiểm tra toàn bộ 12 oligo trên mô hình SantaLucia Nearest-Neighbor: ΔTm <= 1.6°C, không phát hiện bắt cặp chéo 3'-dimer giữa 4 kênh FAM/HEX/ROX/Cy5.",
            "Tm Primer = 58.2–59.6°C | Tm Probe = 66.5–68.1°C | Đặc hiệu in-silico 100%",
            "NAS://RD-2026-002/01_Gate1_De_Cuong/Primer_Design_Audit_Report.pdf",
            "2026-11-29T14:00:00+07:00",
        ),
        (
            "LOG-0004", "RD-2026-002", "NV-ABT-06", 2, "SOP-QPCR-02",
            "[Gate 2] Tối ưu Ma trận DoE Nhiệt độ gắn mồi (56°C – 62°C) & Nồng độ Mg2+",
            "Tại 59.5°C và Mg2+ 3.0 mM, cả 4 kênh huỳnh quang đều lên đường cong Sigmoid sắc nét, không xuất hiện primer-dimer ở giếng NTC sau 45 chu kỳ.",
            "Hiệu suất E = 98.4% | R² = 0.998 | Ct(IC) = 27.6 ± 0.21",
            "NAS://RD-2026-002/02_Gate2_Toi_Uu_DoE/CFX_Amplification_Plot_Run04.png",
            "2026-12-04T16:30:00+07:00",
        ),
        # --- ECR-2026-001 (Hiện ở Gate 3: có lịch sử Gate 1 ECR -> Gate 2 DoE -> Gate 3 Thẩm định) ---
        (
            "LOG-0005", "ECR-2026-001", "NV-ABT-07", 1, "ECR-INIT-01",
            "[Gate 1] Đề cương Cải tiến ECR & Đánh giá Tác động Thay đổi Đệm Rửa Số 2",
            "Phân tích nguyên nhân: Wash Buffer 2 hiện hành chứa 70% Ethanol giữ nước làm kéo dài bước sấy hạt từ 8 phút. Lập phương án thay thế hệ dung môi bay hơi nhanh.",
            "Mục tiêu sấy khô <= 3 phút | Không đổi thành phần Lysis & Elution",
            "NAS://ECR-2026-001/01_Gate1_Ho_So_ECR/ECR-2026-001_Impact_Analysis.docx",
            "2026-11-25T11:00:00+07:00",
        ),
        (
            "LOG-0006", "ECR-2026-001", "NV-ABT-07", 2, "SOP-ECR-01",
            "[Gate 2] Khảo sát DoE 3 Công thức Wash Buffer 2 Mới (WB2-A, WB2-B, WB2-C)",
            "Công thức WB2-B giúp hạt từ khô hoàn toàn sau 2.5 phút trên thanh từ máy EQ-EXTR-01, chỉ số A260/A230 tăng từ 1.75 lên 1.98 (sạch muối hơn bản cũ).",
            "Chốt công thức khóa thiết kế (Design Freeze): WB2-B | A260/A230 = 1.98",
            "NAS://ECR-2026-001/02_Gate2_Toi_Uu_DoE/BM-LAB_WashBuffer_DoE.xlsx",
            "2026-12-01T15:20:00+07:00",
        ),
        (
            "LOG-0007", "ECR-2026-001", "NV-ABT-07", 3, "SOP-ECR-02",
            "[Gate 3] Thẩm định Đối đầu Trực tiếp 30 Mẫu Thực địa (Lô hiện hành vs Lô cải tiến WB2-B)",
            "Tổng thời gian chạy máy giảm từ 32 phút xuống 23 phút; 30/30 mẫu tương đồng kết quả định tính và định lượng 100%, không ức chế phản ứng qPCR.",
            "ΔCt trung bình = -0.18 (tốt hơn nhẹ so với lô cũ) | CV lặp lại = 1.4%",
            "NAS://ECR-2026-001/03_Gate3_Tham_Dinh/SideBySide_30Samples_Summary.xlsx",
            "2026-12-05T15:00:00+07:00",
        ),
        # --- ECR-2026-002 (Hiện ở Gate 4: đang sản xuất thử nghiệm chuyển giao 3 lô Pilot) ---
        (
            "LOG-0008", "ECR-2026-002", "NV-ABT-02", 3, "SOP-ECR-03",
            "[Gate 3] Hoàn tất Thẩm định Không Nhiễu Phổ Huỳnh Quang FAM/VIC & Lão hóa 37°C",
            "Chất chỉ thị màu xanh trơ quang học không làm thay đổi nền RFU (< 1.8%), độ nhạy LoD giữ nguyên tại 10 copies/phản ứng sau 14 ngày ủ 37°C.",
            "Baseline RFU lệch +1.4% (< ngưỡng 3%) | LoD95% = 10 copies/rxn",
            "NAS://ECR-2026-002/03_Gate3_Tham_Dinh/Optical_Interference_Validation.pdf",
            "2026-11-28T16:10:00+07:00",
        ),
        (
            "LOG-0009", "ECR-2026-002", "NV-ABT-02", 4, "SOP-ECR-04",
            "[Gate 4] Pha chế & Kiểm định Độ Đồng nhất 3 Lô Sản xuất Pilot (LOT-P01, P02, P03)",
            "Đã pha chế 3 lô Pilot quy mô 5.000 test/lô theo dự thảo Master BMR; đang kiểm tra tiêu chuẩn xuất xưởng COA và hoàn thiện tờ HDSD mới trước khi mở Gate 5.",
            "CV liên lô 3 lô Pilot = 1.65% (<= 3%) | |ΔCt| liên lô = 0.22 chu kỳ",
            "NAS://ECR-2026-002/04_Gate4_Pilot_BMR/Pilot_3Lots_QC_Summary.xlsx",
            "2026-12-05T17:00:00+07:00",
        ),
    ]
    conn.executemany("INSERT OR REPLACE INTO rd_experiment_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", exp_logs)

    # Sinh 64 ticket tổng hợp có cấu trúc thực tế trải qua các trạng thái để kho dữ liệu >= 60 ticket theo chuẩn Đề 03
    base_time = dt.datetime(2026, 11, 15, 8, 0, tzinfo=dt.timezone.utc)
    requesters = ["NV-ABT-02", "NV-ABT-04", "NV-ABT-06", "NV-ABT-07"]
    seed_tickets = []

    templates = [
        # Nhóm 1: SOFTWARE_LIMS_SUPPORT (22 tickets)
        ("Cài đặt phần mềm đọc dữ liệu qPCR CFX Maestro trên máy trạm",
         "Nhờ bộ phận hỗ trợ cài đặt phần mềm APP-CFX-MAESTRO trên máy trạm PC-RD-0{i} để phân tích đường chuẩn lô thử nghiệm.",
         "SOFTWARE_LIMS_SUPPORT", "LOW", 48, "EXECUTED", "APP-CFX-MAESTRO", 1, "NV-ABT-05", 0),
        ("Khẩn cấp: Phần mềm LIMS bị khóa phiên khi đang nhập lô thẩm định",
         "Tài khoản APP-LIMS-OP trên máy trạm Lab phân tử bị treo khóa phiên ngay giữa ca chạy mẫu thẩm định IVD, cần mở khóa khẩn cấp!",
         "SOFTWARE_LIMS_SUPPORT", "CRITICAL", 2, "PLANNED", "APP-LIMS-OP", 1, "NV-ABT-05", 0),
        ("Hỗ trợ cài phần mềm đọc kết quả trên máy cá nhân",
         "Tôi mới đổi máy laptop, nhờ cài giúp phần mềm phân tích dữ liệu phòng thí nghiệm.",
         "SOFTWARE_LIMS_SUPPORT", "LOW", 48, "NEED_INFO", None, 1, "NV-ABT-05", 0),

        # Nhóm 2: EQUIPMENT_REAGENT_ALLOCATION (22 tickets)
        ("Đăng ký sử dụng máy tách chiết hạt từ tự động EQ-EXTR-01 cho Đợt 1",
         "Đề nghị cấp lịch sử dụng 1 máy EQ-EXTR-01 trong 5 ngày để chạy sàng lọc 4 dòng hạt từ theo đề cương RD-2026-001.",
         "EQUIPMENT_REAGENT_ALLOCATION", "HIGH", 8, "PENDING_APPROVAL", "EQ-EXTR-01", 1, "NV-ABT-03", 1),
        ("Yêu cầu xuất kho 4 lọ enzyme ENZ-TAQ-LOT01 phối chế thử nghiệm",
         "Đề nghị xuất kho 4 lọ ENZ-TAQ-LOT01 phục vụ tối ưu công thức đệm MasterMix cho đề tài RD-2026-004.",
         "EQUIPMENT_REAGENT_ALLOCATION", "HIGH", 8, "EXECUTED", "ENZ-TAQ-LOT01", 4, "NV-ABT-05", 1),
        ("Xin cấp enzyme Proteinase K cho thí nghiệm tách chiết",
         "Nhờ xuất kho giúp một ít enzyme ENZ-PK-LOT02 để làm thí nghiệm trong tuần này.",
         "EQUIPMENT_REAGENT_ALLOCATION", "MEDIUM", 24, "NEED_INFO", "ENZ-PK-LOT02", 1, "NV-ABT-05", 1),
        ("Yêu cầu xuất 15 lọ ENZ-RT-LOT03 vượt hạn mức sàng lọc",
         "Đề nghị xuất ngay 15 lọ ENZ-RT-LOT03 cho thử nghiệm sơ bộ của nhóm phân tử.",
         "EQUIPMENT_REAGENT_ALLOCATION", "MEDIUM", 24, "REJECTED", "ENZ-RT-LOT03", 15, "NV-ABT-05", 1),

        # Nhóm 3: PROJECT_GATE_ACCESS (20 tickets)
        ("Xin cấp quyền nộp số liệu thực nghiệm vào thư mục NAS-PRJ-IVD-EXTR",
         "Tôi được phân công đo OD600 và độ tinh sạch cho đề tài RD-2026-001, đề nghị cấp quyền truy cập NAS-PRJ-IVD-EXTR trong 30 ngày.",
         "PROJECT_GATE_ACCESS", "HIGH", 8, "PENDING_APPROVAL", "NAS-PRJ-IVD-EXTR", 1, "NV-ABT-03", 1),
        ("Đề nghị cấp quyền truy cập toàn phần kho bí mật NAS-PRJ-ENZ-SECRET",
         "Tôi muốn xem toàn bộ công thức gốc trong thư mục bảo mật NAS-PRJ-ENZ-SECRET để tham khảo thêm.",
         "PROJECT_GATE_ACCESS", "MEDIUM", 24, "REJECTED", "NAS-PRJ-ENZ-SECRET", 1, "NV-ABT-05", 1),
        ("Yêu cầu mở quyền truy cập thư mục dự án trên ổ NAS",
         "Nhờ cấp quyền vào thư mục dự án trên ổ Z giúp tôi để tải biểu mẫu.",
         "PROJECT_GATE_ACCESS", "MEDIUM", 24, "NEED_INFO", None, 1, "NV-ABT-03", 1),
    ]

    idx = 1
    while len(seed_tickets) < 60:
        tpl = templates[(idx - 1) % len(templates)]
        req_id = requesters[(idx - 1) % len(requesters)]
        tid = f"TCK-{idx:04d}"
        t_title = tpl[0] + (f" (Lô #{idx})" if idx > 10 else "")
        t_desc = tpl[1].format(i=(idx % 9) + 1)
        cat, prio, sla, state, target_id, qty, sup_id, req_app = tpl[2:]
        ts = (base_time + dt.timedelta(hours=idx * 3)).isoformat(timespec="seconds")

        payload = {"target_id": target_id, "requested_quantity": qty, "justification": t_desc[:120]}
        phash = compute_payload_hash(payload)
        fp = normalize_ticket_fingerprint(req_id, t_title, t_desc)
        missing = json.dumps(["target_id", "justification"] if state == "NEED_INFO" else [], ensure_ascii=False)
        clar_q = "Vui lòng cung cấp rõ Mã thiết bị/phần mềm/thư mục đích, số lượng cụ thể và Mã đề tài R&D liên quan." if state == "NEED_INFO" else None

        seed_tickets.append((
            tid, req_id, sup_id, t_title, t_desc, cat, prio, sla, state,
            missing, clar_q, json.dumps(["POL-04"] if req_app else ["POL-01"]),
            f"Kế hoạch xử lý chuẩn cho {tid}", json.dumps(payload, ensure_ascii=False),
            phash, None, fp, req_app, ts, ts,
        ))
        idx += 1

    # Thêm 4 cặp ticket trùng lặp & khẩn cấp nâng tổng số lên 64 tickets
    for dup_i in range(1, 5):
        orig = seed_tickets[dup_i - 1]
        tid = f"TCK-{60 + dup_i:04d}"
        ts = (base_time + dt.timedelta(days=10, hours=dup_i)).isoformat(timespec="seconds")
        seed_tickets.append((
            tid, orig[1], orig[2], orig[3], orig[4], orig[5], orig[6], orig[7], "CLOSED",
            "[]", None, '["POL-14"]', f"Đóng tự động do trùng lặp với {orig[0]}", orig[13],
            orig[14], orig[0], orig[16], orig[17], ts, ts,
        ))

    conn.executemany(
        """INSERT OR REPLACE INTO tickets VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )""",
        seed_tickets,
    )

    # Bổ sung các bản ghi phê duyệt & cấp phát khớp cho các ticket ở trạng thái EXECUTED
    for row in seed_tickets:
        tid, req_id, _, _, _, _, _, _, state, _, _, _, _, payload_s, phash, _, _, req_app, ts, _ = row
        if state == "EXECUTED":
            p_obj = json.loads(payload_s)
            app_id = None
            if req_app:
                app_id = f"APR-{tid}"
                conn.execute(
                    "INSERT OR REPLACE INTO approvals VALUES (?, ?, ?, 'APPROVE', ?, 1, 'Đồng ý cấp phát theo kế hoạch R&D', ?)",
                    (app_id, tid, "NV-ABT-01", phash, ts),
                )
            conn.execute(
                "INSERT OR REPLACE INTO user_grants_and_allocations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (f"GRT-{tid}", tid, req_id, p_obj.get("target_id") or "APP-CFX-MAESTRO", p_obj.get("requested_quantity", 1), app_id, ts, "Seed executed record"),
            )

    conn.commit()
    counts = {
        "users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "policies": conn.execute("SELECT COUNT(*) FROM policies").fetchone()[0],
        "assets_and_apps": conn.execute("SELECT COUNT(*) FROM assets_and_apps").fetchone()[0],
        "rd_projects": conn.execute("SELECT COUNT(*) FROM rd_projects").fetchone()[0],
        "rd_project_members": conn.execute("SELECT COUNT(*) FROM rd_project_members").fetchone()[0],
        "rd_project_milestones": conn.execute("SELECT COUNT(*) FROM rd_project_milestones").fetchone()[0],
        "rd_budget_items": conn.execute("SELECT COUNT(*) FROM rd_budget_items").fetchone()[0],
        "rd_scientific_outputs": conn.execute("SELECT COUNT(*) FROM rd_scientific_outputs").fetchone()[0],
        "rd_experiment_logs": conn.execute("SELECT COUNT(*) FROM rd_experiment_logs").fetchone()[0],
        "tickets": conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0],
    }
    conn.close()
    return counts


def main():
    parser = argparse.ArgumentParser(description="Seed / Reset SQLite DB cho Đồ án Đề 03 ABT R&D")
    parser.add_argument("--reset", action="store_true", default=True)
    args = parser.parse_args()
    counts = seed_all(reset=args.reset)
    print(json.dumps({"status": "DATABASE_SEEDED_OK", "counts": counts}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
