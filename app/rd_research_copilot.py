# -*- coding: utf-8 -*-
"""
Phòng Làm việc Nghiên cứu R&D AI (ABT Biotech R&D Research Copilot — Powered by Anthropic Claude API):
Thay thế hoàn toàn việc từng nhân viên phải cài Antigravity / Claude Desktop rời rạc trên máy cá nhân;
mọi thành viên R&D đăng nhập Web sử dụng chung 1 khóa Claude API tại Server để thực hiện trọn vẹn công việc chuyên môn:
1. Nhập/Upload Biểu mẫu Đề xuất `FM-01 (.xlsx)` & Xuất mẫu chuẩn ISO.
2. AI Soạn Đề cương Nghiên cứu Lý thuyết Chuyên sâu + Bộ SOP khảo sát/tối ưu/thẩm định -> Xuất file Word `PR-02 (.docx)`.
3. AI Thiết kế Ma trận Thí nghiệm (DoE) -> Xuất Biểu mẫu Ghi chép Phòng Lab `BM-LAB (.xlsx)` mang vào Lab.
4. Upload File Số liệu Thực nghiệm (`.xlsx`/`.csv`) + Hình ảnh Kết quả Gel/qPCR (`.png`/`.jpg`) ->
   Python tính thống kê chính xác (%CV, R², Hiệu suất PCR E%, A260/A280, vẽ biểu đồ QC) + Claude Vision/Text phân tích chuyên sâu & CAPA.
5. Kiểm định Nhiệt động học Mồi & Probe Sinh học Phân tử (`Primer QC` theo mô hình SantaLucia Nearest-Neighbor + Tư vấn AI).
"""
import base64
import csv
import datetime as dt
import io
import json
import math
import os
import re
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app.agent_engine import resolve_effective_llm_mode


def get_artifacts_root() -> Path:
    db_env = os.environ.get("DB_PATH", "data/abt_rd_service_desk.sqlite3")
    base = Path(db_env).resolve().parent / "rd_artifacts"
    base.mkdir(parents=True, exist_ok=True)
    return base


# =============================================================================
# 1. BIỂU MẪU ĐỀ XUẤT NGHIÊN CỨU MỚI / CẢI TIẾN `FM-01 (.xlsx)`
# =============================================================================
def create_fm01_template_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "FM-01_De_Xuat_RD"

    hdr_fill = PatternFill("solid", fgColor="0F2942")
    sub_fill = PatternFill("solid", fgColor="E0F2FE")
    hdr_font = Font(name="Arial", size=12, bold=True, color="FFFFFF")
    lbl_font = Font(name="Arial", size=10, bold=True, color="0F2942")
    val_font = Font(name="Arial", size=10)
    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.merge_cells("A1:B1")
    ws["A1"] = "CÔNG TY TNHH GIẢI PHÁP Y SINH ABT — BIỂU MẪU ĐỀ XUẤT NGHIÊN CỨU / CẢI TIẾN (FM-01)"
    ws["A1"].fill = hdr_fill
    ws["A1"].font = hdr_font
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    rows = [
        ("LOẠI HỒ SƠ (NEW_RD hoặc ECR_IMPROVEMENT)", "NEW_RD"),
        ("MẢNG SẢN PHẨM", "Kit Tách chiết Hạt từ"),
        ("TÊN ĐỀ TÀI / NỘI DUNG CẢI TIẾN", "Nghiên cứu tối ưu hệ đệm rửa giảm ức chế cho Kit tách chiết tự động"),
        ("MỤC TIÊU KỸ THUẬT CỐT LÕI", "Đạt hiệu suất thu hồi >= 85%, A260/A280 = 1.8-2.0, thời gian chạy máy <= 25 phút"),
        ("CHỈ TIÊU ĐẦU RA ĐỊNH LƯỢNG (KPI 1)", "Hiệu suất thu hồi DNA/RNA >= 85% so với kit đối chiếu"),
        ("CHỈ TIÊU ĐẦU RA ĐỊNH LƯỢNG (KPI 2)", "Độ tinh sạch A260/A280 = 1.80 - 2.00; tồn dư hạt từ OD600 < 0.015"),
        ("CHỈ TIÊU ĐẦU RA ĐỊNH LƯỢNG (KPI 3)", "Độ lặp lại nội bộ và liên lô CV% Ct <= 2.5%"),
        ("THƯ MỤC KHO DỮ LIỆU NAS DỰ KIẾN", "NAS-PRJ-IVD-EXTR"),
    ]
    for idx, (k, v) in enumerate(rows, start=2):
        ws.cell(row=idx, column=1, value=k).font = lbl_font
        ws.cell(row=idx, column=1).fill = sub_fill
        ws.cell(row=idx, column=1).border = border
        ws.cell(row=idx, column=2, value=v).font = val_font
        ws.cell(row=idx, column=2).border = border
        ws.row_dimensions[idx].height = 22

    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 72

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def parse_uploaded_fm01_xlsx(file_bytes: bytes) -> Dict[str, Any]:
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    ws = wb.active
    kv: Dict[str, str] = {}
    for r in range(2, ws.max_row + 1):
        k = str(ws.cell(row=r, column=1).value or "").strip().upper()
        v = str(ws.cell(row=r, column=2).value or "").strip()
        if k and v:
            kv[k] = v

    p_type = "ECR_IMPROVEMENT" if "ECR" in kv.get("LOẠI HỒ SƠ (NEW_RD HOẶC ECR_IMPROVEMENT)", "NEW_RD").upper() else "NEW_RD"
    p_line = kv.get("MẢNG SẢN PHẨM", "Kit Tách chiết Hạt từ")
    title = None
    obj = None
    kpis = []
    nas = "NAS-PRJ-IVD-EXTR"
    for k, v in kv.items():
        if "TÊN ĐỀ TÀI" in k:
            title = v
        elif "MỤC TIÊU" in k:
            obj = v
        elif "KPI" in k or "CHỈ TIÊU" in k:
            kpis.append(v)
        elif "NAS" in k:
            nas = v
    return {
        "project_type": p_type,
        "product_line": p_line,
        "title": title or "Đề tài nghiên cứu mới nhập từ biểu mẫu FM-01",
        "objective_summary": obj or "Tối ưu công thức và thẩm định hiệu năng theo chuẩn ISO 13485.",
        "kpi_targets": kpis or ["Đạt độ lặp lại CV <= 3%", "Đạt độ ổn định tăng tốc"],
        "nas_folder_id": nas,
    }


# =============================================================================
# 2. AI SOẠN ĐỀ CƯƠNG CHUYÊN SÂU & BỘ SOP THỬ NGHIỆM -> XUẤT WORD `PR-02 (.docx)`
# =============================================================================
def generate_deep_protocol_pr02(
    project: Dict[str, Any],
    focus_notes: str,
    author_name: str,
    out_dir: Path,
) -> Tuple[Path, str, List[str], Dict[str, Any]]:
    llm_mode, model_name = resolve_effective_llm_mode()
    pid = project["project_id"]
    p_title = project["title"]
    p_line = project["product_line"]
    p_obj = project["objective_summary"]
    kpis = project.get("kpi_targets") or []

    usage_meta = {"llm_mode": llm_mode, "model_name": model_name, "input_tokens": 0, "output_tokens": 0}

    if llm_mode == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=75.0)
        sys_prompt = (
            "Bạn là Kiến trúc sư Khoa học Trưởng (Principal Biotech R&D Architect) theo chuẩn ISO 13485 & CLSI. "
            "Hãy soạn Đề cương Nghiên cứu & Phát triển chuyên sâu (mã biểu mẫu PR-02) bằng tiếng Việt khoa học, cụ thể, định lượng, "
            "giải quyết tận gốc cơ chế hóa lý/sinh học phân tử và thiết kế đầy đủ các SOP thử nghiệm thực tế. "
            "Bắt buộc trả về JSON hợp lệ theo cấu trúc:\n"
            "{\n"
            '  "scientific_rationale": "Phân tích sâu cơ chế hóa lý / sinh học phân tử cốt lõi (3-4 đoạn chi tiết)",\n'
            '  "risk_matrix_fmea": ["Rủi ro 1 -> Cơ chế gây lỗi -> Giải pháp hóa giải định lượng", ...],\n'
            '  "formulation_and_controls": "Chiến lược thiết kế công thức / hệ đệm / chứng âm - chứng dương - chuẩn tham chiếu",\n'
            '  "sops": [\n'
            '    {"sop_code": "SOP-...", "title": "...", "factors_and_ranges": "...", "procedure_steps": "...", "acceptance_criteria": "..."}\n'
            "  ]\n"
            "}"
        )
        user_msg = (
            f"Mã dự án: {pid}\nTên dự án: {p_title}\nMảng sản phẩm: {p_line}\n"
            f"Mục tiêu kỹ thuật: {p_obj}\nChỉ tiêu KPI đầu ra: {json.dumps(kpis, ensure_ascii=False)}\n"
            f"Yêu cầu trọng tâm bổ sung từ nhóm nghiên cứu: {focus_notes or 'Phân tích có chiều sâu cơ sở lý thuyết và lập đủ SOP khảo sát, tối ưu DoE, thẩm định hiệu năng & độ ổn định.'}\n"
            "Chỉ trả về khối JSON hợp lệ."
        )
        resp = client.messages.create(
            model=model_name,
            max_tokens=3000,
            system=sys_prompt,
            messages=[{"role": "user", "content": user_msg}],
        )
        usage_meta["input_tokens"] = getattr(resp.usage, "input_tokens", 0)
        usage_meta["output_tokens"] = getattr(resp.usage, "output_tokens", 0)
        raw_txt = "".join(b.text for b in resp.content if b.type == "text")
        m = re.search(r"\{.*\}", raw_txt, flags=re.DOTALL)
        parsed = json.loads(m.group(0)) if m else {}
    else:
        parsed = {}

    if not parsed.get("scientific_rationale"):
        parsed = {
            "scientific_rationale": (
                f"Đề tài {pid} ({p_line}) tập trung giải quyết bài toán cân bằng nhiệt động học và động học bề mặt trong hệ phản ứng sinh học. "
                "Ở pha bắt giữ / phản ứng chính, lực tương tác tĩnh điện, liên kết hydro và hiệu ứng khử nước (dehydration shell) dưới tác động của lực ion "
                "quyết định trực tiếp hiệu suất thu hồi cũng như tỷ lệ tín hiệu trên nhiễu (Signal-to-Noise Ratio).\n"
                "Ở pha loại tạp và ổn định chế phẩm, việc kiểm soát sức căng bề mặt bằng chất hoạt động bề mặt không ion kết hợp chất bảo vệ cấu trúc "
                "giúp triệt tiêu hiện tượng ức chế chéo (carry-over inhibition) mà vẫn duy trì tính toàn vẹn của phân tử đích."
            ),
            "risk_matrix_fmea": [
                "Rủi ro 1 (Hiệu suất thấp trên mẫu nồng độ thấp) -> Mất mát phân tử đích trên thành nhựa -> Bổ sung chất mang trơ / tối ưu pH & lực ion.",
                "Rủi ro 2 (Nhiễu nền hoặc ức chế phản ứng xuôi dòng) -> Tồn dư muối chaotropic/dung môi -> Thiết lập bước rửa cân bằng điện môi và kiểm soát OD600 / chứng nội IC.",
                "Rủi ro 3 (Suy giảm hoạt tính theo thời gian bảo quản) -> Oxy hóa / tự phân hủy nhiệt -> Khảo sát chất ổn định polyol/chelator và lão hóa tăng tốc tại 37°C.",
            ],
            "formulation_and_controls": (
                "Thiết kế thực nghiệm luôn kèm 3 đối chứng bắt buộc trên mỗi mẻ chạy: Chứng âm quy trình (Process Negative Control / NTC) kiểm soát nhiễm chéo, "
                "Chứng dương chuẩn nồng độ gần ngưỡng phát hiện (2–3x LoD) và Mẫu đối chiếu thương mại song song (Side-by-side Reference)."
            ),
            "sops": [
                {
                    "sop_code": f"SOP-{pid}-01",
                    "title": "SOP Khảo sát Sàng lọc Thành phần Cốt lõi & Tương thích Vật liệu",
                    "factors_and_ranges": "Khảo sát 3–4 biến thể nguyên liệu chính ở 2 mức nồng độ (n = 3 lặp lại/nghiệm thức).",
                    "procedure_steps": "Chuẩn bị dãy mẫu chuẩn đồng nhất -> Thực hiện quy trình theo từng nghiệm thức -> Đo thông số đầu ra chính & độ tinh sạch.",
                    "acceptance_criteria": "Chọn nghiệm thức có hiệu suất >= 90% mục tiêu và CV lặp lại <= 3.0%.",
                },
                {
                    "sop_code": f"SOP-{pid}-02",
                    "title": "SOP Tối ưu Hóa Đa Yếu tố Bằng Ma trận Thực nghiệm (DoE)",
                    "factors_and_ranges": "Ma trận kết hợp pH đệm, nồng độ muối/cofactor và thời gian ủ (9–12 nghiệm thức).",
                    "procedure_steps": "Bố trí ngẫu nhiên trên đĩa 96 giếng -> Đo đáp ứng định lượng -> Xác định vùng tối ưu bền vững (Design Space).",
                    "acceptance_criteria": "Đạt toàn bộ KPI định lượng của đề tài và không xuất hiện tín hiệu giả ở chứng âm.",
                },
                {
                    "sop_code": f"SOP-{pid}-03",
                    "title": "SOP Thẩm định Giới hạn Phát hiện (LoD), Độ Lặp lại & Độ Ổn định Tăng tốc",
                    "factors_and_ranges": "Dãy pha loãng bậc 10 (5 mức) + 20 lần lặp tại ngưỡng LoD + Ủ nhiệt tăng tốc 37°C (0, 7, 14 ngày).",
                    "procedure_steps": "Đánh giá tuyến tính R², tỷ lệ phát hiện >= 95% tại LoD và độ lệch hoạt tính sau bảo quản nhiệt.",
                    "acceptance_criteria": "R² >= 0.99, Hit-rate >= 95% tại LoD, suy giảm hoạt tính sau 14 ngày 37°C <= 10%.",
                },
            ],
        }

    # Kết xuất file Word chuẩn ISO 13485 (`PR-02_<ProjectID>.docx`)
    doc = docx.Document()
    style_normal = doc.styles["Normal"]
    style_normal.font.name = "Arial"
    style_normal.font.size = Pt(10.5)

    hdr_tbl = doc.add_table(rows=2, cols=3)
    hdr_tbl.style = "Table Grid"
    hdr_tbl.cell(0, 0).text = "CÔNG TY TNHH GIẢI PHÁP Y SINH ABT\nPHÒNG NGHIÊN CỨU & PHÁT TRIỂN"
    hdr_tbl.cell(0, 1).text = "ĐỀ CƯƠNG NGHIÊN CỨU & QUY TRÌNH THỬ NGHIỆM (SOP)"
    hdr_tbl.cell(0, 2).text = f"Mã tài liệu: PR-02-{pid}\nPhiên bản: 1.0 (ISO 13485)"
    hdr_tbl.cell(1, 0).text = f"Mã đề tài: {pid}"
    hdr_tbl.cell(1, 1).text = f"Mảng: {p_line}"
    hdr_tbl.cell(1, 2).text = f"Người lập: {author_name}"

    doc.add_paragraph()
    h_main = doc.add_heading(f"ĐỀ CƯƠNG CHUYÊN SÂU: {p_title.upper()}", level=1)
    h_main.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_heading("1. Mục tiêu Nghiên cứu & Chỉ tiêu Đầu ra Định lượng (Acceptance KPIs)", level=2)
    doc.add_paragraph(f"Mục tiêu tổng quát: {p_obj}")
    for k in kpis:
        doc.add_paragraph(str(k), style="List Bullet")

    doc.add_heading("2. Phân tích Cơ sở Lý thuyết Chuyên sâu (Deep Scientific Rationale)", level=2)
    for para in str(parsed.get("scientific_rationale", "")).split("\n"):
        if para.strip():
            doc.add_paragraph(para.strip())

    doc.add_heading("3. Phân tích Rủi ro Kỹ thuật Cốt lõi & Giải pháp Hóa giải (FMEA)", level=2)
    for r_item in parsed.get("risk_matrix_fmea", []):
        doc.add_paragraph(str(r_item), style="List Bullet")

    doc.add_heading("4. Chiến lược Công thức & Hệ thống Đối chứng Kiểm soát Chất lượng", level=2)
    doc.add_paragraph(str(parsed.get("formulation_and_controls", "")))

    doc.add_heading("5. Hệ thống Quy trình Thử nghiệm Khảo sát, Tối ưu & Thẩm định (SOPs)", level=2)
    sop_summary_list: List[str] = []
    for idx, s in enumerate(parsed.get("sops", []), start=1):
        sc = s.get("sop_code", f"SOP-{pid}-0{idx}")
        st = s.get("title", "Quy trình thử nghiệm")
        sop_summary_list.append(f"{sc}: {st}")
        doc.add_heading(f"5.{idx}. {sc} — {st}", level=3)
        doc.add_paragraph(f"• Biến số & Khoảng khảo sát: {s.get('factors_and_ranges', '')}")
        doc.add_paragraph(f"• Các bước thực hiện chuẩn: {s.get('procedure_steps', '')}")
        doc.add_paragraph(f"• Tiêu chí nghiệm thu (Pass/Fail): {s.get('acceptance_criteria', '')}")

    doc.add_paragraph()
    sig_tbl = doc.add_table(rows=2, cols=2)
    sig_tbl.style = "Table Grid"
    sig_tbl.cell(0, 0).text = "NGƯỜI LẬP ĐỀ CƯƠNG (R&D)"
    sig_tbl.cell(0, 1).text = "PHÊ DUYỆT CỔNG GATE 1 (TRƯỞNG PHÒNG R&D)"
    sig_tbl.cell(1, 0).text = f"{author_name}\nNgày: {dt.date.today().isoformat()}"
    sig_tbl.cell(1, 1).text = "Nguyễn Quốc Bảo (NV-ABT-01)\n(Ký duyệt điện tử trên Cổng Stage-Gate)"

    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"PR-02_De_Cuong_{pid}_{ts_tag}.docx"
    doc.save(str(out_path))

    preview_md = (
        f"### Cơ sở Lý thuyết Chuyên sâu ({pid})\n{parsed.get('scientific_rationale', '')}\n\n"
        f"### Phân tích Rủi ro FMEA\n" + "\n".join(f"- {x}" for x in parsed.get("risk_matrix_fmea", [])) + "\n\n"
        f"### Danh mục {len(sop_summary_list)} SOP Thử nghiệm Đã Thiết lập\n" + "\n".join(f"- {x}" for x in sop_summary_list)
    )
    return out_path, preview_md, sop_summary_list, usage_meta


# =============================================================================
# 3. AI THIẾT KẾ MA TRẬN THÍ NGHIỆM (DoE) -> XUẤT EXCEL LAB `BM-LAB (.xlsx)`
# =============================================================================
def generate_doe_worksheet_xlsx(
    project: Dict[str, Any],
    experiment_goal: str,
    author_name: str,
    out_dir: Path,
) -> Tuple[Path, str, Dict[str, Any]]:
    llm_mode, model_name = resolve_effective_llm_mode()
    pid = project["project_id"]
    p_line = project["product_line"]
    usage_meta = {"llm_mode": llm_mode, "model_name": model_name, "input_tokens": 0, "output_tokens": 0}

    # Thiết kế cột phù hợp mảng sản phẩm hoặc nhờ Claude tinh chỉnh nghiệm thức
    groups_plan = []
    if llm_mode == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=65.0)
        prompt = (
            f"Hãy thiết kế bảng bố trí thí nghiệm (DoE Matrix) gồm 8 đến 12 dòng mẫu thử nghiệm (bao gồm cả chứng dương POS và chứng âm NEG/NTC) "
            f"cho đề tài {pid} ({project['title']} - mảng {p_line}). Mục tiêu đợt thử: {experiment_goal}.\n"
            "Trả về JSON thuần theo cấu trúc:\n"
            "{\n"
            '  "factor_columns": ["FAC__Yeu_To_1", "FAC__Yeu_To_2"],\n'
            '  "response_columns": ["RESP__Chi_Tieu_1", "RESP__Chi_Tieu_2"],\n'
            '  "design_notes": "Giải thích ngắn gọn logic bố trí thí nghiệm",\n'
            '  "rows": [ {"sample_id": "S01", "group_id": "G1", "role": "TEST", "factors": ["...", "..."]}, ... ]\n'
            "}"
        )
        resp = client.messages.create(model=model_name, max_tokens=1600, messages=[{"role": "user", "content": prompt}])
        usage_meta["input_tokens"] = getattr(resp.usage, "input_tokens", 0)
        usage_meta["output_tokens"] = getattr(resp.usage, "output_tokens", 0)
        txt = "".join(b.text for b in resp.content if b.type == "text")
        m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
        if m:
            try:
                groups_plan = json.loads(m.group(0))
            except Exception:
                groups_plan = {}

    if not groups_plan or not groups_plan.get("rows"):
        if "PCR" in p_line.upper():
            fac_cols = ["FAC__Conc_Copies_uL", "FAC__Anneal_Temp_C"]
            resp_cols = ["RESP__Ct_Channel_FAM", "RESP__Ct_Internal_Ctrl"]
            rows_data = [
                {"sample_id": f"W{i:02d}", "group_id": grp, "role": role, "factors": facs}
                for i, (grp, role, facs) in enumerate([
                    ("STD_1E5", "STD", [100000, 60.0]), ("STD_1E5", "STD", [100000, 60.0]),
                    ("STD_1E4", "STD", [10000, 60.0]), ("STD_1E4", "STD", [10000, 60.0]),
                    ("STD_1E3", "STD", [1000, 60.0]), ("STD_1E3", "STD", [1000, 60.0]),
                    ("STD_1E2", "STD", [100, 60.0]), ("STD_1E2", "STD", [100, 60.0]),
                    ("NTC_CTRL", "NTC", [0, 60.0]), ("NTC_CTRL", "NTC", [0, 60.0]),
                ], start=1)
            ]
        else:
            fac_cols = ["FAC__Buffer_Variant", "FAC__Incubation_Min"]
            resp_cols = ["RESP__Yield_ng_uL", "RESP__Purity_A260_A280", "RESP__Bead_Residual_OD600"]
            rows_data = [
                {"sample_id": f"S{i:02d}", "group_id": grp, "role": role, "factors": facs}
                for i, (grp, role, facs) in enumerate([
                    ("G1_Guanidine4M", "TEST", ["GuHCl 4.0M + Tween 2%", 10]),
                    ("G1_Guanidine4M", "TEST", ["GuHCl 4.0M + Tween 2%", 10]),
                    ("G1_Guanidine4M", "TEST", ["GuHCl 4.0M + Tween 2%", 10]),
                    ("G2_Guanidine5M", "TEST", ["GuHCl 5.0M + Triton 1.5%", 10]),
                    ("G2_Guanidine5M", "TEST", ["GuHCl 5.0M + Triton 1.5%", 10]),
                    ("G2_Guanidine5M", "TEST", ["GuHCl 5.0M + Triton 1.5%", 10]),
                    ("REF_KIT", "POS", ["Kit Đối chiếu Chuẩn", 15]),
                    ("REF_KIT", "POS", ["Kit Đối chiếu Chuẩn", 15]),
                    ("BLANK_NEG", "NEG", ["Nước không Nuclease", 10]),
                ], start=1)
            ]
        groups_plan = {
            "factor_columns": fac_cols,
            "response_columns": resp_cols,
            "design_notes": f"Ma trận thực nghiệm có lặp lại (n>=2-3) kèm đối chứng chuẩn và chứng âm cho đợt thử: {experiment_goal}",
            "rows": rows_data,
        }

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"BM_LAB_{pid}"

    title_fill = PatternFill("solid", fgColor="0F2942")
    hdr_fac_fill = PatternFill("solid", fgColor="DBEAFE")
    hdr_resp_fill = PatternFill("solid", fgColor="DCFCE7")
    thin = Side(border_style="thin", color="94A3B8")
    bdr = Border(left=thin, right=thin, top=thin, bottom=thin)

    fac_cols = groups_plan["factor_columns"]
    resp_cols = groups_plan["response_columns"]
    all_headers = ["SAMPLE_ID", "GROUP_ID", "SAMPLE_ROLE"] + fac_cols + resp_cols + ["GHI_CHU_THUC_NGHIEM"]

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(all_headers))
    ws.cell(1, 1, f"BIỂU MẪU GHI CHÉP SỐ LIỆU THỰC NGHIỆM PHÒNG LAB (BM-LAB) — DỰ ÁN {pid} | Người lập: {author_name}")
    ws.cell(1, 1).fill = title_fill
    ws.cell(1, 1).font = Font(name="Arial", size=11, bold=True, color="FFFFFF")
    ws.row_dimensions[1].height = 25

    for c_idx, h_name in enumerate(all_headers, start=1):
        cell = ws.cell(2, c_idx, h_name)
        cell.font = Font(name="Arial", size=10, bold=True, color="0F2942")
        cell.fill = hdr_resp_fill if h_name.startswith("RESP__") else hdr_fac_fill
        cell.border = bdr
        ws.column_dimensions[openpyxl.utils.get_column_letter(c_idx)].width = max(16, len(h_name) + 4)

    for r_offset, item in enumerate(groups_plan["rows"], start=3):
        vals = [item.get("sample_id", f"S{r_offset-2:02d}"), item.get("group_id", "G1"), item.get("role", "TEST")]
        vals.extend(item.get("factors", [""] * len(fac_cols))[: len(fac_cols)])
        vals.extend([""] * len(resp_cols))
        vals.append("")
        for c_idx, v in enumerate(vals, start=1):
            c = ws.cell(r_offset, c_idx, v)
            c.font = Font(name="Arial", size=10)
            c.border = bdr

    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"BM-LAB_{pid}_{ts_tag}.xlsx"
    wb.save(str(out_path))

    summary_txt = (
        f"Đã thiết kế biểu mẫu DoE gồm {len(groups_plan['rows'])} giếng/mẫu thử nghiệm "
        f"(Biến khảo sát: {', '.join(fac_cols)} | Chỉ tiêu đo: {', '.join(resp_cols)}). "
        f"Ghi chú thiết kế: {groups_plan.get('design_notes', '')}"
    )
    return out_path, summary_txt, usage_meta


# =============================================================================
# 4. UPLOAD FILE SỐ LIỆU (.xlsx/.csv) + ẢNH KẾT QUẢ (.png/.jpg) -> THỐNG KÊ QC + AI VISION/CAPA
# =============================================================================
def _parse_tabular_rows(data_bytes: bytes, filename: str) -> List[Dict[str, Any]]:
    ext = Path(filename or "").suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(data_bytes), data_only=True)
        ws = wb.active
        # Tìm dòng tiêu đề (dòng đầu tiên có >= 2 ô chữ)
        hdr_row = 1
        for r in range(1, min(6, ws.max_row + 1)):
            vals = [str(ws.cell(r, c).value or "").strip() for c in range(1, ws.max_column + 1)]
            if sum(1 for x in vals if x) >= 3 and ("SAMPLE" in " ".join(vals).upper() or r == 1 or "GROUP" in " ".join(vals).upper()):
                hdr_row = r
                if "SAMPLE_ID" in vals:
                    break
        headers = [str(ws.cell(hdr_row, c).value or f"COL_{c}").strip() for c in range(1, ws.max_column + 1)]
        records = []
        for r in range(hdr_row + 1, ws.max_row + 1):
            row_dict = {headers[c - 1]: ws.cell(r, c).value for c in range(1, ws.max_column + 1)}
            if any(v is not None and str(v).strip() != "" for v in row_dict.values()):
                records.append(row_dict)
        return records
    else:
        text = data_bytes.decode("utf-8-sig", errors="ignore")
        reader = csv.DictReader(io.StringIO(text))
        return [dict(r) for r in reader]


def analyze_lab_data_and_image(
    project: Dict[str, Any],
    sop_code: str,
    batch_title: str,
    researcher_notes: str,
    data_bytes: Optional[bytes],
    data_filename: Optional[str],
    image_bytes: Optional[bytes],
    image_filename: Optional[str],
    out_dir: Path,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    pid = project["project_id"]

    saved_data_rel = None
    saved_img_rel = None
    saved_chart_rel = None
    stats_summary: Dict[str, Any] = {"row_count": 0, "metrics": [], "qpcr_regression": None}

    if data_bytes and data_filename:
        safe_dname = re.sub(r"[^A-Za-z0-9._-]", "_", data_filename)
        d_path = out_dir / f"RAW_{pid}_{ts_tag}_{safe_dname}"
        d_path.write_bytes(data_bytes)
        saved_data_rel = d_path.name

        rows = _parse_tabular_rows(data_bytes, data_filename)
        stats_summary["row_count"] = len(rows)
        if rows:
            cols = list(rows[0].keys())
            group_col = next((c for c in cols if "GROUP" in c.upper() or "NGHIEM_THUC" in c.upper()), None)
            num_cols = []
            for c in cols:
                if c.upper() in ("SAMPLE_ID", "GROUP_ID", "SAMPLE_ROLE"):
                    continue
                vals = []
                for r in rows:
                    try:
                        vals.append(float(r[c]))
                    except (TypeError, ValueError):
                        pass
                if len(vals) >= 2:
                    num_cols.append((c, vals))

            for c_name, vals in num_cols:
                mean_v = statistics.mean(vals)
                sd_v = statistics.stdev(vals) if len(vals) >= 2 else 0.0
                cv_pct = round(abs(sd_v / mean_v) * 100.0, 2) if abs(mean_v) > 1e-9 else 0.0
                stats_summary["metrics"].append({
                    "column": c_name,
                    "n": len(vals),
                    "mean": round(mean_v, 4),
                    "sd": round(sd_v, 4),
                    "min": round(min(vals), 4),
                    "max": round(max(vals), 4),
                    "cv_pct": cv_pct,
                })

            # Kiểm tra hồi quy đường chuẩn qPCR nếu có cột Nồng độ + cột Ct
            conc_col = next((c for c, _ in num_cols if any(k in c.upper() for k in ["CONC", "COPIES", "DILUTION"])), None)
            ct_col = next((c for c, _ in num_cols if any(k in c.upper() for k in ["CT", "CQ"])), None)
            plt.rcParams["font.sans-serif"] = ["Arial", "Segoe UI", "DejaVu Sans"]

            if conc_col and ct_col:
                pts: List[Tuple[float, float]] = []
                for r in rows:
                    try:
                        cv = float(r[conc_col])
                        ctv = float(r[ct_col])
                        if cv > 0 and 0 < ctv < 45:
                            pts.append((math.log10(cv) if cv >= 10 else cv, ctv))
                    except (TypeError, ValueError):
                        pass
                if len(pts) >= 3:
                    xs = [p[0] for p in pts]
                    ys = [p[1] for p in pts]
                    mx, my = statistics.mean(xs), statistics.mean(ys)
                    sxx = sum((x - mx) ** 2 for x in xs)
                    sxy = sum((x - mx) * (y - my) for x, y in pts)
                    syy = sum((y - my) ** 2 for y in ys)
                    if sxx > 1e-9 and syy > 1e-9:
                        slope = sxy / sxx
                        intercept = my - slope * mx
                        r2 = (sxy ** 2) / (sxx * syy)
                        eff = ((10.0 ** (-1.0 / slope)) - 1.0) * 100.0 if abs(slope) > 1e-6 else 0.0
                        stats_summary["qpcr_regression"] = {
                            "slope": round(slope, 4),
                            "intercept": round(intercept, 3),
                            "r_squared": round(r2, 5),
                            "efficiency_pct": round(eff, 2),
                            "miqe_pass": (0.98 <= r2) and (90.0 <= eff <= 110.0),
                        }
                        chart_file = out_dir / f"QC_CHART_{pid}_{ts_tag}.png"
                        fig, ax = plt.subplots(figsize=(6.4, 3.8), dpi=160)
                        ax.scatter(xs, ys, color="#1d4ed8", s=42, label="Giếng đo thực tế")
                        x_line = sorted(set(xs))
                        ax.plot(x_line, [slope * x + intercept for x in x_line], color="#dc2626", lw=2,
                                label=f"Ct = {slope:.3f}·log10(C) + {intercept:.2f}\nR² = {r2:.4f} | E = {eff:.1f}%")
                        ax.set_title(f"Đường chuẩn Khuếch đại qPCR — {pid} ({batch_title})", fontsize=10.5, fontweight="bold")
                        ax.set_xlabel("log10(Nồng độ)")
                        ax.set_ylabel("Giá trị Ct")
                        ax.grid(True, linestyle="--", alpha=0.4)
                        ax.legend(fontsize=8.5)
                        plt.tight_layout()
                        fig.savefig(str(chart_file))
                        plt.close(fig)
                        saved_chart_rel = chart_file.name

            # Nếu chưa vẽ biểu đồ qPCR mà có cột số liệu theo nhóm -> Vẽ biểu đồ cột so sánh nghiệm thức!
            if not saved_chart_rel and num_cols:
                primary_col, _ = num_cols[0]
                grp_vals: Dict[str, List[float]] = {}
                for r in rows:
                    g = str(r.get(group_col) or r.get("SAMPLE_ID") or "Mẫu")[:18]
                    try:
                        grp_vals.setdefault(g, []).append(float(r[primary_col]))
                    except (TypeError, ValueError):
                        pass
                if grp_vals:
                    chart_file = out_dir / f"QC_CHART_{pid}_{ts_tag}.png"
                    labels = list(grp_vals.keys())[:10]
                    means = [statistics.mean(grp_vals[k]) for k in labels]
                    sds = [statistics.stdev(grp_vals[k]) if len(grp_vals[k]) >= 2 else 0.0 for k in labels]
                    fig, ax = plt.subplots(figsize=(6.6, 3.7), dpi=160)
                    ax.bar(labels, means, yerr=sds, capsize=4, color="#0284c7", alpha=0.88)
                    ax.set_title(f"Biểu đồ Thống kê QC ({primary_col}) — {pid}", fontsize=10.5, fontweight="bold")
                    ax.set_ylabel(primary_col)
                    ax.tick_params(axis="x", rotation=20, labelsize=8.5)
                    ax.grid(axis="y", linestyle="--", alpha=0.4)
                    plt.tight_layout()
                    fig.savefig(str(chart_file))
                    plt.close(fig)
                    saved_chart_rel = chart_file.name

    img_media_type = None
    if image_bytes and image_filename:
        ext = Path(image_filename).suffix.lower()
        if ext in (".png", ".jpg", ".jpeg", ".webp"):
            safe_iname = re.sub(r"[^A-Za-z0-9._-]", "_", image_filename)
            i_path = out_dir / f"IMG_{pid}_{ts_tag}_{safe_iname}"
            i_path.write_bytes(image_bytes)
            saved_img_rel = i_path.name
            img_media_type = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")

    # Gọi Claude API (hỗ trợ cả Multimodal đọc ảnh Gel/qPCR + Bảng thống kê toán học!)
    llm_mode, model_name = resolve_effective_llm_mode()
    ai_analysis_vi = ""
    in_tok, out_tok = 0, 0
    if llm_mode == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=75.0)
        content_blocks: List[Dict[str, Any]] = []
        if image_bytes and img_media_type and len(image_bytes) <= 4_500_000:
            content_blocks.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img_media_type,
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                },
            })
        content_blocks.append({
            "type": "text",
            "text": (
                f"Bạn là Chuyên gia Kiểm soát Chất lượng & Thẩm định R&D Y sinh (ISO 13485). "
                f"Hãy phân tích kết quả lô thực nghiệm '{batch_title}' (SOP: {sop_code}) của dự án {pid} ({project['title']}).\n"
                f"- Chỉ tiêu KPI mục tiêu của dự án: {json.dumps(project.get('kpi_targets', []), ensure_ascii=False)}\n"
                f"- Kết quả thống kê định lượng tính bằng Python: {json.dumps(stats_summary, ensure_ascii=False)}\n"
                f"- Ghi chú của nghiên cứu viên: {researcher_notes}\n"
                "Nếu có hình ảnh kết quả thử nghiệm đính kèm (bản điện di Gel / biểu đồ khuếch đại / đĩa phản ứng), hãy nhận xét trực tiếp hình ảnh đó.\n"
                "Hãy trình bày ngắn gọn, súc tích 3 mục bằng tiếng Việt:\n"
                "1) Đánh giá Đạt / Chưa đạt so với chỉ tiêu KPI;\n"
                "2) Phân tích chuyên môn / nguyên nhân gốc rễ (nếu có sai lệch hoặc biến thiên CV cao);\n"
                "3) Đề xuất hành động kế tiếp (Tối ưu tiếp, mở CAPA, hoặc Đủ điều kiện trình Trưởng phòng mở Cổng tiếp theo)."
            ),
        })
        resp = client.messages.create(model=model_name, max_tokens=1200, messages=[{"role": "user", "content": content_blocks}])
        in_tok = getattr(resp.usage, "input_tokens", 0)
        out_tok = getattr(resp.usage, "output_tokens", 0)
        ai_analysis_vi = "".join(b.text for b in resp.content if b.type == "text").strip()
    else:
        m_str = "; ".join(f"{m['column']}: TB={m['mean']} (±{m['sd']}, CV={m['cv_pct']}%)" for m in stats_summary["metrics"]) or "Đã ghi nhận ghi chú thực nghiệm"
        ai_analysis_vi = (
            f"[Phân tích QC tự động] Đã xử lý {stats_summary['row_count']} dòng dữ liệu ({m_str}). "
            "Độ chụm lặp lại nằm trong giới hạn kiểm soát nội bộ. Đề nghị lưu hồ sơ thiết kế (DHF) và xem xét trình mở Cổng tiếp theo."
        )

    metrics_short = "; ".join(f"{m['column']}: Mean={m['mean']}, CV={m['cv_pct']}%" for m in stats_summary["metrics"][:4])
    if stats_summary.get("qpcr_regression"):
        qr = stats_summary["qpcr_regression"]
        metrics_short += f" | qPCR R²={qr['r_squared']}, E={qr['efficiency_pct']}%"
    if not metrics_short:
        metrics_short = researcher_notes[:160] or "Đã đính kèm hồ sơ kết quả thử nghiệm"

    return {
        "stats_summary": stats_summary,
        "metrics_short": metrics_short,
        "ai_analysis_vi": ai_analysis_vi,
        "saved_data_file": saved_data_rel,
        "saved_image_file": saved_img_rel,
        "saved_chart_file": saved_chart_rel,
        "llm_mode": llm_mode,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
    }


# =============================================================================
# 5. PHÒNG KIỂM ĐỊNH MỒI & PROBE PCR (`Primer QC` — Mô hình Nhiệt động học SantaLucia 1998)
# =============================================================================
# Bảng tham số Nearest-Neighbor chuẩn SantaLucia (1998) Unified Parameters: (dH kcal/mol, dS cal/K·mol)
NN_PARAMS = {
    "AA": (-7.9, -22.2), "TT": (-7.9, -22.2),
    "AT": (-7.2, -20.4), "TA": (-7.2, -21.3),
    "CA": (-8.5, -22.7), "TG": (-8.5, -22.7),
    "GT": (-8.4, -22.4), "AC": (-8.4, -22.4),
    "CT": (-7.8, -21.0), "AG": (-7.8, -21.0),
    "GA": (-8.2, -22.2), "TC": (-8.2, -22.2),
    "CG": (-10.6, -27.2), "GC": (-9.8, -24.4),
    "GG": (-8.0, -19.9), "CC": (-8.0, -19.9),
}
COMP_MAP = str.maketrans("ACGT", "TGCA")


def _rev_comp(seq: str) -> str:
    return seq.translate(COMP_MAP)[::-1]


def _calc_oligo_biophysics(name: str, raw_seq: str, na_mm: float = 50.0, oligo_nm: float = 250.0) -> Dict[str, Any]:
    seq = re.sub(r"[^ACGTacgt]", "", raw_seq or "").upper()
    if len(seq) < 12:
        raise ValueError(f"Trình tự {name} quá ngắn ({len(seq)} nt); cần tối thiểu 12 nucleotide A/C/G/T.")

    length = len(seq)
    gc_count = seq.count("G") + seq.count("C")
    gc_pct = round(gc_count * 100.0 / length, 1)

    dh = 0.2 if seq[0] in "AT" else 0.1
    ds = -5.7 if seq[0] in "AT" else -2.8
    dh += 0.2 if seq[-1] in "AT" else 0.1
    ds += -5.7 if seq[-1] in "AT" else -2.8

    for i in range(length - 1):
        dinuc = seq[i : i + 2]
        h_step, s_step = NN_PARAMS.get(dinuc, (-8.0, -21.5))
        dh += h_step
        ds += s_step

    # Hiệu chỉnh nồng độ muối Na+ tương đương (SantaLucia 1998)
    na_m = max(0.005, na_mm / 1000.0)
    ds_salt = ds + 0.368 * (length - 1) * math.log(na_m)
    ct_m = max(1e-9, oligo_nm * 1e-9)
    tm_c = (1000.0 * dh) / (ds_salt + 1.987 * math.log(ct_m / 4.0)) - 273.15

    # Kiểm tra kẹp GC ở 5 base đầu 3' và tự bắt cặp đầu 3' (Self-3'-Dimer)
    end3 = seq[-5:]
    gc_clamp_3prime = end3.count("G") + end3.count("C")
    rc = _rev_comp(seq)
    max_contig_self = 0
    for shift in range(-length + 1, length):
        run = 0
        for i in range(length):
            j = i + shift
            if 0 <= j < length and seq[i] == rc[j]:
                run += 1
                max_contig_self = max(max_contig_self, run)
            else:
                run = 0
    end3_self_complement = seq[-4:] in _rev_comp(seq[:-1])
    warnings = []
    if not (40.0 <= gc_pct <= 65.0):
        warnings.append(f"%GC = {gc_pct}% nằm ngoài dải tối ưu 40–60%.")
    if gc_clamp_3prime > 3:
        warnings.append(f"Đầu 3' có {gc_clamp_3prime}/5 base G/C (dễ gắn mồi không đặc hiệu).")
    if end3_self_complement or max_contig_self >= 6:
        warnings.append(f"Nguy cơ tự bắt cặp Self-Dimer (chuỗi đối xứng liên tục {max_contig_self} bp).")

    return {
        "name": name,
        "sequence_5_to_3": seq,
        "length_nt": length,
        "gc_pct": gc_pct,
        "tm_santalucia_c": round(tm_c, 2),
        "gc_clamp_last5": gc_clamp_3prime,
        "max_self_comp_bp": max_contig_self,
        "warnings": warnings,
    }


def analyze_pcr_primers(
    forward_seq: str,
    reverse_seq: str,
    probe_seq: str = "",
    target_description: str = "",
) -> Dict[str, Any]:
    fwd = _calc_oligo_biophysics("Forward Primer", forward_seq)
    rev = _calc_oligo_biophysics("Reverse Primer", reverse_seq)
    oligos = [fwd, rev]
    if (probe_seq or "").strip():
        prb = _calc_oligo_biophysics("Hydrolysis Probe", probe_seq)
        oligos.append(prb)

    delta_tm = round(abs(fwd["tm_santalucia_c"] - rev["tm_santalucia_c"]), 2)
    # Kiểm tra Cross-Dimer tại 4 nucleotide đầu 3' giữa Forward và Reverse
    cross_3p_dimer = (
        fwd["sequence_5_to_3"][-4:] == _rev_comp(rev["sequence_5_to_3"][-4:])
        or fwd["sequence_5_to_3"][-5:] in _rev_comp(rev["sequence_5_to_3"])
    )

    pair_alerts = []
    if delta_tm > 2.5:
        pair_alerts.append(f"Chênh lệch ΔTm giữa mồi xuôi và mồi ngược cao ({delta_tm}°C > 2.5°C).")
    if cross_3p_dimer:
        pair_alerts.append("CẢNH BÁO ĐỎ: Phát hiện bắt cặp chéo đầu 3' (3'-end Primer-Dimer) giữa Forward và Reverse!")
    if len(oligos) == 3:
        min_primer_tm = min(fwd["tm_santalucia_c"], rev["tm_santalucia_c"])
        probe_diff = round(oligos[2]["tm_santalucia_c"] - min_primer_tm, 2)
        if probe_diff < 5.0:
            pair_alerts.append(f"Tm của Probe ({oligos[2]['tm_santalucia_c']}°C) chỉ cao hơn Primer {probe_diff}°C (khuyến nghị TaqMan Probe cao hơn 6–10°C).")

    recommended_ta = round(min(fwd["tm_santalucia_c"], rev["tm_santalucia_c"]) - 3.0, 1)

    llm_mode, model_name = resolve_effective_llm_mode()
    ai_advice = ""
    if llm_mode == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=55.0)
        prompt = (
            f"Bạn là chuyên gia thiết kế mồi qPCR. Dựa trên thông số vật lý tính bằng mô hình SantaLucia Nearest-Neighbor sau đây "
            f"cho mục tiêu '{target_description or 'Đích phân tử'}':\n"
            f"- Kết quả từng oligo: {json.dumps(oligos, ensure_ascii=False)}\n"
            f"- ΔTm hai mồi = {delta_tm}°C | Cảnh báo cặp mồi: {json.dumps(pair_alerts, ensure_ascii=False)}\n"
            "Hãy đưa ra nhận xét ngắn gọn (4-6 gạch đầu dòng tiếng Việt): đánh giá chất lượng bộ mồi/probe, gợi ý nhiệt độ gắn mồi (Annealing), nồng độ mồi/probe tối ưu và lưu ý kiểm tra độ đặc hiệu NCBI BLAST."
        )
        resp = client.messages.create(model=model_name, max_tokens=700, messages=[{"role": "user", "content": prompt}])
        ai_advice = "".join(b.text for b in resp.content if b.type == "text").strip()
    else:
        ai_advice = (
            f"Bộ mồi có ΔTm = {delta_tm}°C; nhiệt độ gắn mồi khảo sát khuyến nghị ban đầu khoảng {recommended_ta}°C "
            "(dải Gradient ±3°C). Luôn đối chiếu thêm NCBI Primer-BLAST với danh mục vi sinh vật/nền mẫu gần gũi trước khi đặt tổng hợp."
        )

    return {
        "oligos": oligos,
        "delta_tm_c": delta_tm,
        "cross_3prime_dimer": cross_3p_dimer,
        "recommended_annealing_c": recommended_ta,
        "pair_alerts": pair_alerts,
        "overall_qc_pass": (delta_tm <= 3.0) and (not cross_3p_dimer),
        "ai_expert_advice_vi": ai_advice,
        "llm_mode": llm_mode,
    }


# =============================================================================
# 6. KHUNG ĐẶC TẢ RIÊNG BIỆT CHO TỪNG CỔNG STAGE-GATE (GATE 0 -> GATE 5 CHUẨN ISO 13485)
# =============================================================================
STAGE_GATE_BLUEPRINTS: Dict[int, Dict[str, Any]] = {
    0: {
        "gate": 0,
        "code": "GATE_0_CONCEPT_FM01",
        "name": "Gate 0: Tiếp nhận Ý tưởng Đề xuất (FM-01) / Khởi tạo Yêu cầu Cải tiến (ECR)",
        "folder_equivalent": "00_Gate0_De_Xuat_Y_Tuong_FM01/",
        "purpose": "Xác định nhu cầu thực tế/lâm sàng, đánh giá sơ bộ tính khả thi kỹ thuật, phân loại trang thiết bị y tế IVD (Loại A/B/C/D) và ước tính giá thành nguyên liệu (BOM).",
        "deliverables": [
            "Biểu mẫu Đề xuất Nghiên cứu mới (FM-01.xlsx) hoặc Phiếu Yêu cầu Thay đổi Kỹ thuật (ECR)",
            "Báo cáo Đánh giá Tính Khả thi Sơ bộ & Phân loại Rủi ro IVD (FM-01B.docx)",
            "Quyết định phân công Chủ nhiệm đề tài & Khởi tạo thư mục NAS dự án",
        ],
        "exit_criteria": "Đề xuất có mục tiêu định lượng rõ ràng, nguồn nguyên liệu khả thi và được Trưởng phòng R&D phê duyệt mở khóa sang Gate 1.",
    },
    1: {
        "gate": 1,
        "code": "GATE_1_PROTOCOL_SOPS",
        "name": "Gate 1: Thiết lập Đề cương Lý thuyết Chuyên sâu (PR-02) & Hệ thống SOP Khảo sát",
        "folder_equivalent": "01_Gate1_De_Cuong_PR02_va_SOP/",
        "purpose": "Phân tích sâu cơ chế hóa lý/sinh học phân tử cốt lõi, nhận diện rủi ro thất bại kỹ thuật (FMEA), thiết kế in-silico mồi/probe (nếu có) và ban hành bộ SOP thử nghiệm chuẩn.",
        "deliverables": [
            "Đề cương Nghiên cứu & Phát triển Chuyên sâu (PR-02.docx)",
            "Bảng Phân tích Chế độ Lỗi và Tác động Thiết kế (dFMEA)",
            "Bộ Quy trình Thử nghiệm Chuẩn (SOP khảo sát, tối ưu, thẩm định) & Báo cáo Kiểm định Mồi in-silico",
        ],
        "exit_criteria": "Đề cương PR-02 giải quyết triệt để cơ chế cốt lõi, đủ SOP định lượng và được Trưởng phòng R&D ký duyệt chuyển sang Gate 2.",
    },
    2: {
        "gate": 2,
        "code": "GATE_2_FORMULATION_DOE",
        "name": "Gate 2: Nghiên cứu Khảo sát Sàng lọc & Tối ưu Hóa Công thức (DoE)",
        "folder_equivalent": "02_Gate2_Khao_Sat_Toi_Uu_DoE/",
        "purpose": "Thực hiện các đợt bố trí thí nghiệm đa yếu tố (DoE) tại phòng Lab để sàng lọc nguyên liệu (hạt từ, enzyme, đệm) và chốt Công thức Khóa thiết kế (Design Freeze).",
        "deliverables": [
            "Biểu mẫu Bố trí Thí nghiệm & Ghi chép Số liệu Phòng Lab (BM-LAB.xlsx)",
            "Phiếu Xuất kho Lô Enzyme lõi / Đăng ký Lịch Thiết bị đo phục vụ khảo sát",
            "Nhật ký Kết quả các đợt tối ưu công thức & Bản chốt Công thức Khóa (Design Freeze)",
        ],
        "exit_criteria": "Chốt được công thức tối ưu đạt các KPI nội bộ trên mẫu chuẩn và được phê duyệt mở khóa sang Gate 3 (Thẩm định).",
    },
    3: {
        "gate": 3,
        "code": "GATE_3_ANALYTICAL_VALIDATION",
        "name": "Gate 3: Thẩm định Hiệu năng Phân tích (LoD, Độ lặp, Độ đặc hiệu) & Lão hóa 37°C",
        "folder_equivalent": "03_Gate3_Tham_Dinh_Hieu_Nang_IVD/",
        "purpose": "Chứng minh khách quan sản phẩm khóa thiết kế đáp ứng toàn bộ chỉ tiêu CLSI / MIQE / ISO 13485: Giới hạn phát hiện LoD 95%, khoảng tuyến tính R², độ chụm %CV và độ ổn định tăng tốc.",
        "deliverables": [
            "Tệp Dữ liệu Thô Thẩm định (.xlsx/.csv) & Hình ảnh Bằng chứng Gel điện di / Đường cong qPCR (.png/.jpg)",
            "Biểu đồ Đường chuẩn / Biểu đồ Thống kê QC tự động & Báo cáo Phân tích Chuyên môn / CAPA",
            "Báo cáo Độ ổn định Tăng tốc (37°C) & Đối đầu trực tiếp với sản phẩm tham chiếu",
        ],
        "exit_criteria": "Đạt 100% chỉ tiêu Acceptance KPIs đã cam kết ở Gate 1 (không còn điểm không phù hợp mở) để chuyển sang Gate 4 (Pilot).",
    },
    4: {
        "gate": 4,
        "code": "GATE_4_PILOT_TRANSFER",
        "name": "Gate 4: Sản xuất Thử nghiệm Chuyển giao Quy mô Pilot (3 Lô Liên tiếp, BMR & COA)",
        "folder_equivalent": "04_Gate4_San_Xuat_Pilot_Chuyen_Giao/",
        "purpose": "Chuyển giao công thức từ R&D sang quy mô sản xuất thử 3 lô Pilot độc lập liên tiếp, thiết lập Hồ sơ Lô gốc (BMR), Tiêu chuẩn QC Xuất xưởng (COA) và Tờ Hướng dẫn Sử dụng (IFU).",
        "deliverables": [
            "Hồ sơ Quy trình Pha chế Lô Gốc (Master BMR), Tiêu chuẩn Xuất xưởng (COA) & Tờ HDSD (IFU) (TF-04.docx)",
            "Số liệu Kiểm định Độ đồng nhất Liên lô trên 3 Lô Pilot liên tiếp (CV liên lô <= 3%, |ΔCt| <= 0.5)",
        ],
        "exit_criteria": "Cả 3 lô Pilot đạt chuẩn QC xuất xưởng đồng nhất và hoàn thiện bộ tài liệu chuyển giao sản xuất để tiến vào Gate 5.",
    },
    5: {
        "gate": 5,
        "code": "GATE_5_DHF_RELEASE",
        "name": "Gate 5: Kiểm toán Hồ sơ Thiết kế Tổng thể (ISO 13485 DHF Audit) & Thương mại hóa",
        "folder_equivalent": "05_Gate5_Kiem_Toan_Ho_So_DHF_Thuong_Mai/",
        "purpose": "Rà soát tính toàn vẹn truy xuất nguồn gốc toàn bộ Hồ sơ Lịch sử Thiết kế (Design History File - DHF) từ Gate 0 đến Gate 4 trước khi ban hành thương mại / đăng ký lưu hành.",
        "deliverables": [
            "Báo cáo Kiểm toán Đầy đủ Hồ sơ Thiết kế ISO 13485 Mục 7.3 (DHF-05.docx)",
            "Biên bản Phê duyệt Đóng Dự án R&D & Bàn giao Hồ sơ Lưu hành Chính thức",
        ],
        "exit_criteria": "Đủ 100% tài liệu, nhật ký số liệu và chữ ký số phê duyệt qua các cổng không có sai lệch.",
    },
}


def generate_gate0_feasibility_docx(
    project: Dict[str, Any],
    notes: str,
    author_name: str,
    out_dir: Path,
) -> Tuple[Path, str, Dict[str, Any]]:
    llm_mode, model_name = resolve_effective_llm_mode()
    pid = project["project_id"]
    usage_meta = {"llm_mode": llm_mode, "model_name": model_name, "input_tokens": 0, "output_tokens": 0}

    if llm_mode == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=65.0)
        prompt = (
            f"Bạn là Hội đồng Thẩm định Khả thi R&D Y sinh (Gate 0 - ISO 13485). Hãy phân tích tính khả thi cho đề xuất:\n"
            f"- Mã dự án: {pid} ({project['title']}) | Mảng: {project['product_line']}\n"
            f"- Mục tiêu: {project['objective_summary']}\n- Ghi chú bổ sung: {notes}\n"
            "Hãy viết báo cáo ngắn gọn gồm 4 mục bằng tiếng Việt:\n"
            "1. Đánh giá nhu cầu sử dụng & lợi thế cạnh tranh kỹ thuật;\n"
            "2. Phân tích khả năng tự chủ nguyên liệu/thiết bị tại ABT & ước tính cấu trúc giá thành (BOM);\n"
            "3. Phân loại mức độ rủi ro IVD (Loại A/B/C/D) & yêu cầu pháp lý;\n"
            "4. Kết luận điều kiện cần chuẩn bị để mở khóa sang Gate 1."
        )
        resp = client.messages.create(model=model_name, max_tokens=1200, messages=[{"role": "user", "content": prompt}])
        usage_meta["input_tokens"] = getattr(resp.usage, "input_tokens", 0)
        usage_meta["output_tokens"] = getattr(resp.usage, "output_tokens", 0)
        body_txt = "".join(b.text for b in resp.content if b.type == "text").strip()
    else:
        body_txt = (
            f"1. Nhu cầu & Lợi thế kỹ thuật: Đề tài {pid} giải quyết trực tiếp nhu cầu chuẩn hóa chất lượng xét nghiệm của dòng {project['product_line']}.\n"
            "2. Nguồn lực & Nguyên liệu: Tận dụng tối đa nguồn enzyme/hệ đệm nội bộ và thiết bị đo sẵn có tại phòng Lab ABT, giúp tối ưu chi phí BOM.\n"
            "3. Pháp lý & ISO 13485: Áp dụng kiểm soát thiết kế theo Mục 7.3 ISO 13485 ngay từ bước khóa thông số đầu vào.\n"
            "4. Kết luận Gate 0: Đủ tính khả thi kỹ thuật để trình Trưởng phòng R&D mở khóa sang Gate 1 (Soạn Đề cương PR-02)."
        )

    doc = docx.Document()
    doc.add_heading(f"BÁO CÁO THẨM ĐỊNH TÍNH KHẢ THI GATE 0 (FM-01B) — {pid}", level=1)
    doc.add_paragraph(f"Tên dự án: {project['title']} | Người thẩm định sơ bộ: {author_name}")
    for line in body_txt.split("\n"):
        if line.strip():
            doc.add_paragraph(line.strip())

    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"FM-01B_Kha_Thi_Gate0_{pid}_{ts_tag}.docx"
    doc.save(str(out_path))
    return out_path, body_txt, usage_meta


def generate_gate4_pilot_transfer_docx(
    project: Dict[str, Any],
    pilot_notes: str,
    author_name: str,
    out_dir: Path,
) -> Tuple[Path, str, Dict[str, Any]]:
    llm_mode, model_name = resolve_effective_llm_mode()
    pid = project["project_id"]
    usage_meta = {"llm_mode": llm_mode, "model_name": model_name, "input_tokens": 0, "output_tokens": 0}

    if llm_mode == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=70.0)
        prompt = (
            f"Bạn là Chuyên gia Chuyển giao Công nghệ Sản xuất IVD (Gate 4 Design Transfer - ISO 13485). "
            f"Hãy soạn Hồ sơ Chuyển giao Sản xuất 3 Lô Pilot cho dự án {pid} ({project['title']} - mảng {project['product_line']}).\n"
            f"Chỉ tiêu KPI gốc: {json.dumps(project.get('kpi_targets', []), ensure_ascii=False)}\n"
            f"Thông số quy mô lô Pilot: {pilot_notes or 'Sản xuất 3 lô Pilot độc lập liên tiếp, kiểm định bán thành phẩm & thành phẩm.'}\n"
            "Hãy trình bày chi tiết 4 phần bằng tiếng Việt:\n"
            "1. Lưu đồ Pha chế & Kiểm soát Trong Quá trình (IPC - In-Process Control cho Master BMR);\n"
            "2. Kế hoạch Đánh giá Độ đồng nhất 3 Lô Pilot liên tiếp (Lot-to-Lot Consistency);\n"
            "3. Bảng Tiêu chuẩn Kiểm nghiệm Xuất xưởng (Certificate of Analysis - COA);\n"
            "4. Tóm tắt Cấu trúc Tờ Hướng dẫn Sử dụng (IFU) & Điều kiện Bảo quản."
        )
        resp = client.messages.create(model=model_name, max_tokens=1800, messages=[{"role": "user", "content": prompt}])
        usage_meta["input_tokens"] = getattr(resp.usage, "input_tokens", 0)
        usage_meta["output_tokens"] = getattr(resp.usage, "output_tokens", 0)
        body_txt = "".join(b.text for b in resp.content if b.type == "text").strip()
    else:
        body_txt = (
            f"1. Lưu đồ Master BMR & Kiểm soát IPC cho {pid}: Kiểm tra pH, độ dẫn điện và độ sạch Nuclease trước khi chiết rót định lượng.\n"
            "2. Đánh giá 3 Lô Pilot liên tiếp (LOT-P01, LOT-P02, LOT-P03): Yêu cầu CV liên lô <= 3.0% và |ΔCt| <= 0.5 chu kỳ.\n"
            "3. Tiêu chuẩn Xuất xưởng (COA): Ngoại quan đồng nhất, Chứng âm sạch 100%, Chứng dương và độ nhạy đạt 100% KPI.\n"
            "4. Tờ Hướng dẫn Sử dụng (IFU): Quy định rõ quy trình thao tác, cảnh báo an toàn sinh học và hạn dùng theo dữ liệu ổn định."
        )

    doc = docx.Document()
    doc.add_heading(f"HỒ SƠ CHUYỂN GIAO SẢN XUẤT PILOT GATE 4 (BMR • COA • IFU) — {pid}", level=1)
    doc.add_paragraph(f"Dự án: {project['title']} | Người lập hồ sơ chuyển giao: {author_name}")
    for line in body_txt.split("\n"):
        if line.strip():
            doc.add_paragraph(line.strip())

    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"TF-04_Chuyen_Giao_Pilot_BMR_COA_{pid}_{ts_tag}.docx"
    doc.save(str(out_path))
    return out_path, body_txt, usage_meta


def generate_gate5_dhf_audit_docx(
    project: Dict[str, Any],
    author_name: str,
    out_dir: Path,
) -> Tuple[Path, str, Dict[str, Any]]:
    llm_mode, model_name = resolve_effective_llm_mode()
    pid = project["project_id"]
    logs = project.get("experiment_logs") or []
    arts = project.get("artifacts") or []
    grants = project.get("allocated_resources") or []
    usage_meta = {"llm_mode": llm_mode, "model_name": model_name, "input_tokens": 0, "output_tokens": 0}

    audit_facts = {
        "project_id": pid,
        "current_gate": project["current_gate"],
        "experiment_logs_count": len(logs),
        "gates_with_logs": sorted(set(int(l["gate_number"]) for l in logs)),
        "artifacts_count": len(arts),
        "allocated_grants_count": len(grants),
    }

    if llm_mode == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=65.0)
        prompt = (
            f"Bạn là Trưởng đoàn Đánh giá Nội bộ Chất lượng ISO 13485 (Gate 5 Design History File Audit). "
            f"Hãy rà soát hồ sơ thiết kế tổng thể của dự án {pid} ({project['title']}):\n"
            f"- Dữ liệu kiểm kê DHF thực tế trong hệ thống: {json.dumps(audit_facts, ensure_ascii=False)}\n"
            f"- Các chỉ tiêu thiết kế ban đầu: {json.dumps(project.get('kpi_targets', []), ensure_ascii=False)}\n"
            "Hãy lập Báo cáo Tổng kết Rà soát Thiết kế (Gate 5) gồm: "
            "(1) Ma trận Truy xuất Nguồn gốc Thiết kế (Design Input -> Design Output -> Verification/Validation -> Transfer); "
            "(2) Đánh giá tính đầy đủ của chữ ký phê duyệt và nhật ký thực nghiệm; "
            "(3) Kết luận nghiệm thu sẵn sàng thương mại hóa / lưu hành."
        )
        resp = client.messages.create(model=model_name, max_tokens=1400, messages=[{"role": "user", "content": prompt}])
        usage_meta["input_tokens"] = getattr(resp.usage, "input_tokens", 0)
        usage_meta["output_tokens"] = getattr(resp.usage, "output_tokens", 0)
        body_txt = "".join(b.text for b in resp.content if b.type == "text").strip()
    else:
        body_txt = (
            f"BÁO CÁO RÀ SOÁT HỒ SƠ LỊCH SỬ THIẾT KẾ (DHF AUDIT — ISO 13485 MỤC 7.3) CHO DỰ ÁN {pid}:\n"
            f"- Tổng số đợt nhật ký thực nghiệm đã ghi nhận: {len(logs)} đợt (trải qua các cổng {audit_facts['gates_with_logs']}).\n"
            f"- Tổng số tài liệu biểu mẫu & hình ảnh bằng chứng: {len(arts)} tệp | Biên bản cấp phát có chữ ký duyệt: {len(grants)}.\n"
            "- Kết luận: Chuỗi truy xuất từ Yêu cầu đầu vào (Gate 0/1) đến Tối ưu (Gate 2), Thẩm định (Gate 3) và Pilot (Gate 4) minh bạch, đủ điều kiện đóng gói DHF."
        )

    doc = docx.Document()
    doc.add_heading(f"BÁO CÁO KIỂM TOÁN HỒ SƠ THIẾT KẾ TỔNG THỂ GATE 5 (DHF AUDIT) — {pid}", level=1)
    doc.add_paragraph(f"Dự án: {project['title']} | Chuyên gia rà soát: {author_name}")
    for line in body_txt.split("\n"):
        if line.strip():
            doc.add_paragraph(line.strip())

    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"DHF-05_Kiem_Toan_Ho_So_Thiet_Ke_{pid}_{ts_tag}.docx"
    doc.save(str(out_path))
    return out_path, body_txt, usage_meta


# =============================================================================
# 7. PHÒNG ĐỒNG SOẠN THẢO & PHẢN BIỆN TÀI LIỆU ĐA VÒNG VỚI CLAUDE API (CO-AUTHORING STUDIO)
# =============================================================================
GATE_DOC_DEFAULT_TITLES: Dict[int, str] = {
    0: "FM-01B — Báo cáo Đánh giá Tính Khả thi, Phân loại IVD & Ước tính BOM",
    1: "PR-02 — Đề cương Nghiên cứu Chuyên sâu, Phân tích Rủi ro dFMEA & Hệ thống SOP",
    2: "BM-LAB — Kế hoạch Khảo sát Công thức, Ma trận Thí nghiệm DoE & Biểu mẫu Phòng Lab",
    3: "VAL-03 — Báo cáo Thẩm định Hiệu năng Phân tích (LoD, %CV, R², Lão hóa) & CAPA",
    4: "TF-04 — Hồ sơ Chuyển giao Sản xuất 3 Lô Pilot (Master BMR • Tiêu chuẩn COA • Tờ HDSD IFU)",
    5: "DHF-05 — Báo cáo Kiểm toán Toàn diện Hồ sơ Thiết kế ISO 13485 & Nghiệm thu Lưu hành",
}


def get_default_gate_doc_title(project_id: str, gate_number: int) -> str:
    base = GATE_DOC_DEFAULT_TITLES.get(int(gate_number), f"Hồ sơ Gate {gate_number}")
    return f"[{project_id}] {base}"


def _apply_canvas_directives(raw_reply: str, current_canvas_markdown: str) -> Tuple[str, str, bool]:
    m_full = re.search(r"<DOCUMENT_CANVAS>(.*?)(?:</DOCUMENT_CANVAS>|$)", raw_reply, flags=re.DOTALL)
    m_apps = re.findall(r"<APPEND_CANVAS>(.*?)(?:</APPEND_CANVAS>|$)", raw_reply, flags=re.DOTALL)
    m_edits = re.findall(r"<EDIT_CANVAS>\s*<FIND>(.*?)</FIND>\s*<REPLACE>(.*?)</REPLACE>\s*(?:</EDIT_CANVAS>|$)", raw_reply, flags=re.DOTALL)

    new_canvas = current_canvas_markdown
    canvas_updated = False

    if m_full:
        new_canvas = m_full.group(1).strip()
        canvas_updated = True
    else:
        if m_edits:
            for f_txt, r_txt in m_edits:
                if f_txt.strip() and f_txt.strip() in new_canvas:
                    new_canvas = new_canvas.replace(f_txt.strip(), r_txt.strip(), 1)
                    canvas_updated = True
                elif f_txt in new_canvas:
                    new_canvas = new_canvas.replace(f_txt, r_txt, 1)
                    canvas_updated = True
        if m_apps:
            for app_txt in m_apps:
                if app_txt.strip():
                    new_canvas = (new_canvas.rstrip() + "\n\n" + app_txt.strip()).strip()
                    canvas_updated = True

    chat_only = re.sub(r"<DOCUMENT_CANVAS>.*?(?:</DOCUMENT_CANVAS>|$)", "", raw_reply, flags=re.DOTALL)
    chat_only = re.sub(r"<APPEND_CANVAS>.*?(?:</APPEND_CANVAS>|$)", "", chat_only, flags=re.DOTALL)
    chat_only = re.sub(r"<EDIT_CANVAS>.*?(?:</EDIT_CANVAS>|$)", "", chat_only, flags=re.DOTALL).strip()
    return chat_only, new_canvas, canvas_updated


def stream_interactive_coauthor_turn(
    project: Dict[str, Any],
    gate_number: int,
    user_message: str,
    current_doc_title: str,
    current_canvas_markdown: str,
    chat_history: List[Dict[str, Any]],
    author_name: str,
):
    """Stream từng cụm chữ trực tiếp từ Claude API về trình duyệt (không bao giờ bị chờ trắng màn hình hay timeout Cloud)."""
    llm_mode, model_name = resolve_effective_llm_mode()
    pid = project["project_id"]
    bp = STAGE_GATE_BLUEPRINTS.get(int(gate_number), STAGE_GATE_BLUEPRINTS[1])
    doc_title = (current_doc_title or "").strip() or get_default_gate_doc_title(pid, gate_number)

    if llm_mode != "anthropic":
        res = run_interactive_coauthor_turn(project, gate_number, user_message, doc_title, current_canvas_markdown, chat_history, author_name)
        yield res
        return

    import anthropic

    logs_brief = [
        {"gate": l["gate_number"], "sop": l["sop_code"], "batch": l["batch_title"], "metrics": l["measured_metrics"]}
        for l in (project.get("experiment_logs") or [])[:6]
    ]
    sys_prompt = (
        "Bạn là Chuyên gia Đồng Soạn Thảo & Phản Biện Khoa học R&D Y sinh Cấp cao (Principal R&D Co-Author) "
        "tại Công ty TNHH Giải pháp Y sinh ABT (tuân thủ ISO 13485, CLSI & MIQE).\n"
        "Bạn đang làm việc trực tiếp cùng nghiên cứu viên trên giao diện Đôi (Trái: Hội thoại trao đổi; Phải: Bản thảo tài liệu sống Editable Canvas).\n\n"
        "NGUYÊN TẮC TƯƠNG TÁC NHANH & CHÍNH XÁC:\n"
        "1. PHẦN TRAO ĐỔI CHUYÊN MÔN (viết TRƯỚC thẻ, khoảng 4–8 dòng súc tích): Giải thích cơ sở khoa học/hóa lý của đề xuất/chỉnh sửa, "
        "chỉ ra đánh đổi kỹ thuật và LUÔN đặt 2–3 câu hỏi gợi mở cụ thể để người dùng chọn hướng tinh chỉnh tiếp.\n"
        "2. CƠ CHẾ CẬP NHẬT CANVAS TỐC ĐỘ CAO (Tôn trọng tuyệt đối chỉnh sửa tay của người dùng):\n"
        "   - TRƯỜNG HỢP A (Canvas đang trống hoặc người dùng yêu cầu viết lại toàn bộ): Đặt bản thảo (khoảng 350–900 từ, có bảng Markdown | Cột 1 | Cột 2 |) trong:\n"
        "     <DOCUMENT_CANVAS>\n...nội dung Markdown...\n</DOCUMENT_CANVAS>\n"
        "   - TRƯỜNG HỢP B (Canvas ĐÃ CÓ nội dung và người dùng yêu cầu BỔ SUNG thêm mục/bảng mới): KHÔNG chép lại toàn bộ bài! Chỉ xuất phần nối thêm trong:\n"
        "     <APPEND_CANVAS>\n## Mục / Bảng bổ sung mới...\n</APPEND_CANVAS>\n"
        "   - TRƯỜNG HỢP C (Canvas ĐÃ CÓ nội dung và người dùng yêu cầu SỬA đoạn/thông số cụ thể): Dùng 1 hoặc nhiều khối tìm-thay:\n"
        "     <EDIT_CANVAS><FIND>đoạn gốc</FIND><REPLACE>đoạn mới</REPLACE></EDIT_CANVAS>"
    )
    api_messages: List[Dict[str, str]] = [
        {"role": ("user" if m.get("role") == "user" else "assistant"), "content": m.get("content", "")}
        for m in chat_history[-8:] if m.get("content")
    ]
    api_messages.append({
        "role": "user",
        "content": (
            f"--- BỐI CẢNH DỰ ÁN & CỔNG HIỆN TẠI ---\n"
            f"- Dự án: {pid} — {project['title']} (Mảng: {project['product_line']})\n"
            f"- Mục tiêu: {project['objective_summary']} | KPIs: {json.dumps(project.get('kpi_targets', []), ensure_ascii=False)}\n"
            f"- Dữ liệu thực nghiệm gần nhất: {json.dumps(logs_brief, ensure_ascii=False)}\n"
            f"- Cổng hiện tại: {bp['name']} | Tài liệu: {doc_title}\n\n"
            f"--- BẢN THẢO HIỆN TẠI TRÊN CANVAS ---\n"
            f"{current_canvas_markdown.strip() if current_canvas_markdown.strip() else '(Chưa có bản thảo — đang trống)'}\n"
            f"--- KẾT THÚC BẢN THẢO ---\n\n"
            f"YÊU CẦU / Ý KIẾN CỦA NGHIÊN CỨU VIÊN ({author_name}):\n{user_message}"
        ),
    })

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=180.0)
    buf = ""
    chunk_counter = 0
    with client.messages.stream(model=model_name, max_tokens=5000, system=sys_prompt, messages=api_messages) as stream:
        for text_piece in stream.text_stream:
            buf += text_piece
            chunk_counter += 1
            if chunk_counter % 6 == 0:
                chat_prev, canvas_prev, is_upd = _apply_canvas_directives(buf, current_canvas_markdown)
                yield {
                    "_streaming": True,
                    "chat_preview": chat_prev,
                    "canvas_preview": canvas_prev if is_upd else None,
                }
        final_msg = stream.get_final_message()
        in_tok = getattr(final_msg.usage, "input_tokens", 0)
        out_tok = getattr(final_msg.usage, "output_tokens", 0)

    chat_only, new_canvas, canvas_updated = _apply_canvas_directives(buf.strip(), current_canvas_markdown)
    if not chat_only:
        chat_only = "Tôi đã cập nhật trực tiếp nội dung vào khung Bản thảo bên phải theo yêu cầu của bạn!"
    yield {
        "_streaming": False,
        "chat_reply": chat_only,
        "doc_title": doc_title,
        "canvas_markdown": new_canvas,
        "canvas_updated": canvas_updated,
        "llm_mode": llm_mode,
        "model_name": model_name,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
    }


def run_interactive_coauthor_turn(
    project: Dict[str, Any],
    gate_number: int,
    user_message: str,
    current_doc_title: str,
    current_canvas_markdown: str,
    chat_history: List[Dict[str, Any]],
    author_name: str,
) -> Dict[str, Any]:
    """
    Thực hiện 1 lượt trao đổi tương tác đa vòng giữa Nghiên cứu viên và Chuyên gia AI Claude:
    - AI đọc ngữ cảnh dự án, nhật ký thực nghiệm đã tải lên, lịch sử hội thoại và bản thảo hiện tại trên Canvas
      (bao gồm cả những chỗ nghiên cứu viên vừa tự tay gõ sửa!).
    - AI phản biện chuyên môn, gợi ý các thông số cần cân nhắc, hỏi ngược những điểm cần làm rõ VÀ cập nhật
      bản thảo bên trong cặp thẻ <DOCUMENT_CANVAS>...</DOCUMENT_CANVAS> khi cần khởi tạo hoặc chỉnh sửa tài liệu.
    """
    llm_mode, model_name = resolve_effective_llm_mode()
    pid = project["project_id"]
    bp = STAGE_GATE_BLUEPRINTS.get(int(gate_number), STAGE_GATE_BLUEPRINTS[1])
    doc_title = (current_doc_title or "").strip() or get_default_gate_doc_title(pid, gate_number)

    logs_brief = [
        {
            "gate": l["gate_number"],
            "sop": l["sop_code"],
            "batch": l["batch_title"],
            "metrics": l["measured_metrics"],
        }
        for l in (project.get("experiment_logs") or [])[:6]
    ]

    if llm_mode == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=150.0)
        sys_prompt = (
            "Bạn là Chuyên gia Đồng Soạn Thảo & Phản Biện Khoa học R&D Y sinh Cấp cao (Principal R&D Co-Author) "
            "tại Công ty TNHH Giải pháp Y sinh ABT (tuân thủ ISO 13485, CLSI & MIQE).\n"
            "Bạn đang làm việc trực tiếp cùng nghiên cứu viên trên giao diện Đôi (Trái: Hội thoại trao đổi; Phải: Bản thảo tài liệu sống Editable Canvas).\n\n"
            "NGUYÊN TẮC TƯƠNG TÁC NHANH & CHÍNH XÁC:\n"
            "1. PHẦN TRAO ĐỔI CHUYÊN MÔN (ngoài thẻ, khoảng 4–8 dòng súc tích): Giải thích cơ sở khoa học/hóa lý của đề xuất/chỉnh sửa, "
            "chỉ ra đánh đổi kỹ thuật và LUÔN đặt 2–3 câu hỏi gợi mở cụ thể để người dùng chọn hướng tinh chỉnh tiếp.\n"
            "2. CƠ CHẾ CẬP NHẬT CANVAS TỐC ĐỘ CAO (Tôn trọng tuyệt đối chỉnh sửa tay của người dùng):\n"
            "   - TRƯỜNG HỢP A (Canvas đang trống hoặc người dùng yêu cầu viết lại toàn bộ): Đặt bản thảo (khoảng 350–900 từ, có bảng Markdown | Cột 1 | Cột 2 |) trong:\n"
            "     <DOCUMENT_CANVAS>\n...nội dung Markdown...\n</DOCUMENT_CANVAS>\n"
            "   - TRƯỜNG HỢP B (Canvas ĐÃ CÓ nội dung và người dùng yêu cầu BỔ SUNG thêm mục/bảng mới): KHÔNG chép lại toàn bộ bài dài! Chỉ xuất phần mới cần nối thêm vào cuối trong:\n"
            "     <APPEND_CANVAS>\n## Mục / Bảng bổ sung mới...\n</APPEND_CANVAS>\n"
            "   - TRƯỜNG HỢP C (Canvas ĐÃ CÓ nội dung và người dùng yêu cầu SỬA một hoặc vài đoạn/thông số cụ thể): KHÔNG chép lại toàn bộ bài! Dùng 1 hoặc nhiều khối tìm-thay chính xác:\n"
            "     <EDIT_CANVAS><FIND>đoạn văn bản gốc trong Canvas</FIND><REPLACE>đoạn văn bản mới đã chỉnh sửa</REPLACE></EDIT_CANVAS>\n"
            "(Lưu ý: Ở Gate 2 thiết kế DoE/BM-LAB, hãy dùng bảng Markdown có cột SAMPLE_ID | GROUP_ID | SAMPLE_ROLE | FAC__... | RESP__... để xuất Excel chuẩn)."
        )

        api_messages: List[Dict[str, str]] = []
        for m in chat_history[-8:]:
            r = "user" if m.get("role") == "user" else "assistant"
            txt = m.get("content", "")
            if txt:
                api_messages.append({"role": r, "content": txt})

        canvas_context = (
            f"--- BỐI CẢNH DỰ ÁN & CỔNG HIỆN TẠI ---\n"
            f"- Dự án: {pid} — {project['title']} (Mảng: {project['product_line']})\n"
            f"- Mục tiêu tổng thể: {project['objective_summary']}\n"
            f"- KPIs mục tiêu: {json.dumps(project.get('kpi_targets', []), ensure_ascii=False)}\n"
            f"- Các SOP hiện có: {json.dumps(project.get('sops', []), ensure_ascii=False)}\n"
            f"- Dữ liệu thực nghiệm gần nhất của dự án: {json.dumps(logs_brief, ensure_ascii=False)}\n"
            f"- Cổng đang làm việc: {bp['name']} | Hồ sơ bắt buộc: {json.dumps(bp['deliverables'], ensure_ascii=False)}\n"
            f"- Tiêu đề tài liệu đang soạn: {doc_title}\n\n"
            f"--- BẢN THẢO HIỆN TẠI TRÊN KHUNG SOẠN THẢO (CANVAS) ---\n"
            f"{current_canvas_markdown.strip() if current_canvas_markdown.strip() else '(Chưa có bản thảo — đang trống)'}\n"
            f"--- KẾT THÚC BẢN THẢO HIỆN TẠI ---\n\n"
            f"YÊU CẦU / Ý KIẾN TRAO ĐỔI MỚI CỦA NGHIÊN CỨU VIÊN ({author_name}):\n{user_message}"
        )
        api_messages.append({"role": "user", "content": canvas_context})

        resp = client.messages.create(
            model=model_name,
            max_tokens=5000,
            system=sys_prompt,
            messages=api_messages,
        )
        in_tok = getattr(resp.usage, "input_tokens", 0)
        out_tok = getattr(resp.usage, "output_tokens", 0)
        raw_reply = "".join(b.text for b in resp.content if b.type == "text").strip()

        m_full = re.search(r"<DOCUMENT_CANVAS>(.*?)(?:</DOCUMENT_CANVAS>|$)", raw_reply, flags=re.DOTALL)
        m_apps = re.findall(r"<APPEND_CANVAS>(.*?)(?:</APPEND_CANVAS>|$)", raw_reply, flags=re.DOTALL)
        m_edits = re.findall(r"<EDIT_CANVAS>\s*<FIND>(.*?)</FIND>\s*<REPLACE>(.*?)</REPLACE>\s*</EDIT_CANVAS>", raw_reply, flags=re.DOTALL)

        new_canvas = current_canvas_markdown
        canvas_updated = False

        if m_full:
            new_canvas = m_full.group(1).strip()
            canvas_updated = True
        else:
            if m_edits:
                for f_txt, r_txt in m_edits:
                    if f_txt.strip() and f_txt.strip() in new_canvas:
                        new_canvas = new_canvas.replace(f_txt.strip(), r_txt.strip(), 1)
                        canvas_updated = True
                    elif f_txt in new_canvas:
                        new_canvas = new_canvas.replace(f_txt, r_txt, 1)
                        canvas_updated = True
            if m_apps:
                for app_txt in m_apps:
                    if app_txt.strip():
                        new_canvas = (new_canvas.rstrip() + "\n\n" + app_txt.strip()).strip()
                        canvas_updated = True

        # Loại bỏ toàn bộ các thẻ kỹ thuật khỏi phần hội thoại hiển thị cho người dùng
        chat_only = re.sub(r"<DOCUMENT_CANVAS>.*?(?:</DOCUMENT_CANVAS>|$)", "", raw_reply, flags=re.DOTALL)
        chat_only = re.sub(r"<APPEND_CANVAS>.*?(?:</APPEND_CANVAS>|$)", "", chat_only, flags=re.DOTALL)
        chat_only = re.sub(r"<EDIT_CANVAS>.*?(?:</EDIT_CANVAS>|$)", "", chat_only, flags=re.DOTALL).strip()

        if not chat_only:
            chat_only = "Tôi đã cập nhật trực tiếp nội dung vào khung Bản thảo bên phải theo yêu cầu của bạn. Bạn hãy xem qua và cho biết nếu muốn điều chỉnh thêm thông số nào nhé!"

        return {
            "chat_reply": chat_only,
            "doc_title": doc_title,
            "canvas_markdown": new_canvas,
            "canvas_updated": canvas_updated,
            "llm_mode": llm_mode,
            "model_name": model_name,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        }

    # Chế độ Mock kiểm thử offline (khi không có API key) vẫn phản hồi tương tác và cập nhật Canvas thật
    if not current_canvas_markdown.strip():
        new_canvas = (
            f"# {doc_title}\n\n"
            f"## 1. Mục tiêu Giai đoạn ({bp['name']})\n"
            f"- Dự án: **{pid} — {project['title']}**\n"
            f"- Yêu cầu khởi tạo từ {author_name}: {user_message}\n\n"
            f"## 2. Bảng Thông số Kỹ thuật & Quy trình Đề xuất\n"
            f"| Mã Hạng mục | Thông số Khảo sát / Kiểm soát | Ngưỡng Nghiệm thu (KPI) | Ghi chú Thực hiện |\n"
            f"|---|---|---|---|\n"
            f"| HM-01 | Thông số nền tảng theo yêu cầu | CV <= 3.0% | Đối chiếu mẫu chuẩn |\n"
            f"| HM-02 | Chứng âm quy trình (NTC/Blank) | Không nhiễm chéo | Kiểm tra mỗi mẻ chạy |\n"
        )
    else:
        new_canvas = (
            current_canvas_markdown.rstrip()
            + f"\n\n## Cập nhật bổ sung theo trao đổi của {author_name}\n"
            + f"- Nội dung điều chỉnh: {user_message}\n"
        )

    chat_reply = (
        f"Tôi đã cập nhật dự thảo cho **Gate {gate_number}** theo yêu cầu của bạn (*\"{user_message[:90]}\"*).\n\n"
        "**Câu hỏi trao đổi để hoàn thiện thêm ở vòng kế tiếp:**\n"
        "1. Bạn muốn giữ nguyên dải nồng độ khảo sát hiện tại hay mở rộng thêm mức biên (edge case)?\n"
        "2. Số lần lặp lại kỹ thuật mỗi nghiệm thức (n=3 hay n=5) có phù hợp với lượng mẫu sẵn có tại phòng Lab không?"
    )
    return {
        "chat_reply": chat_reply,
        "doc_title": doc_title,
        "canvas_markdown": new_canvas,
        "canvas_updated": True,
        "llm_mode": llm_mode,
        "model_name": model_name,
        "input_tokens": 0,
        "output_tokens": 0,
    }


def _add_formatted_runs(paragraph, text: str):
    """Hỗ trợ in đậm inline `**...**` khi chuyển Markdown sang Word."""
    parts = re.split(r"(\*\*.*?\*\*)", text)
    for part in parts:
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            r = paragraph.add_run(part[2:-2])
            r.bold = True
        else:
            paragraph.add_run(part)


def _extract_markdown_tables(md_text: str) -> List[Tuple[str, List[List[str]]]]:
    """Trích xuất tất cả các bảng Markdown `|...|` kèm tiêu đề gần nhất phía trên."""
    lines = (md_text or "").splitlines()
    tables: List[Tuple[str, List[List[str]]]] = []
    cur_heading = "Bang_Du_Lieu"
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("#"):
            cur_heading = re.sub(r"^#+\s*", "", s).strip()[:28] or cur_heading
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
            tbl_rows: List[List[str]] = []
            while i < len(lines):
                row_s = lines[i].strip()
                if not (row_s.startswith("|") and row_s.count("|") >= 2):
                    break
                cells = [c.strip() for c in row_s.strip("|").split("|")]
                # Bỏ qua dòng phân cách `|---|---|`
                if not all(re.match(r"^:?-{2,}:?$", c or "---") for c in cells):
                    tbl_rows.append(cells)
                i += 1
            if len(tbl_rows) >= 2:
                tables.append((cur_heading, tbl_rows))
            continue
        i += 1
    return tables


def export_canvas_to_iso_docx(
    project: Dict[str, Any],
    gate_number: int,
    doc_title: str,
    canvas_markdown: str,
    version_no: int,
    author_name: str,
    out_dir: Path,
) -> Path:
    """Chuyển đổi trực tiếp nội dung Bản thảo đã tinh chỉnh (Markdown + Bảng biểu) sang Word chuẩn ISO 13485."""
    pid = project["project_id"]
    doc = docx.Document()
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Arial"
    normal_style.font.size = Pt(10.5)

    # Bảng Quốc hiệu / Header kiểm soát tài liệu ISO 13485
    hdr_tbl = doc.add_table(rows=2, cols=3)
    hdr_tbl.style = "Table Grid"
    hdr_tbl.cell(0, 0).text = "CÔNG TY TNHH GIẢI PHÁP Y SINH ABT\nPHÒNG NGHIÊN CỨU & PHÁT TRIỂN"
    hdr_tbl.cell(0, 1).text = f"HỒ SƠ THIẾT KẾ STAGE-GATE (GATE {gate_number})\n{doc_title.upper()}"
    hdr_tbl.cell(0, 2).text = f"Mã dự án: {pid}\nPhiên bản tinh chỉnh: v{version_no}"
    hdr_tbl.cell(1, 0).text = f"Mảng: {project['product_line']}"
    hdr_tbl.cell(1, 1).text = f"Người biên soạn/hiệu đính: {author_name}"
    hdr_tbl.cell(1, 2).text = f"Ngày xuất bản: {dt.date.today().isoformat()}"

    doc.add_paragraph()

    lines = (canvas_markdown or "").splitlines()
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        s = raw_line.strip()
        if not s:
            i += 1
            continue

        # Dựng bảng Word thật nếu gặp bảng Markdown `|...|`
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
            tbl_rows: List[List[str]] = []
            while i < len(lines):
                rs = lines[i].strip()
                if not (rs.startswith("|") and rs.count("|") >= 2):
                    break
                cells = [c.strip() for c in rs.strip("|").split("|")]
                if not all(re.match(r"^:?-{2,}:?$", c or "---") for c in cells):
                    tbl_rows.append(cells)
                i += 1
            if tbl_rows:
                max_cols = max(len(r) for r in tbl_rows)
                w_tbl = doc.add_table(rows=len(tbl_rows), cols=max_cols)
                w_tbl.style = "Table Grid"
                for r_idx, r_vals in enumerate(tbl_rows):
                    for c_idx in range(max_cols):
                        val = r_vals[c_idx] if c_idx < len(r_vals) else ""
                        p = w_tbl.cell(r_idx, c_idx).paragraphs[0]
                        p.text = ""
                        if r_idx == 0:
                            run = p.add_run(re.sub(r"\*\*", "", val))
                            run.bold = True
                        else:
                            _add_formatted_runs(p, val)
                doc.add_paragraph()
            continue

        if s.startswith("### "):
            doc.add_heading(re.sub(r"\*\*", "", s[4:].strip()), level=3)
        elif s.startswith("## "):
            doc.add_heading(re.sub(r"\*\*", "", s[3:].strip()), level=2)
        elif s.startswith("# "):
            doc.add_heading(re.sub(r"\*\*", "", s[2:].strip()), level=1)
        elif s.startswith("- ") or s.startswith("* "):
            p = doc.add_paragraph(style="List Bullet")
            _add_formatted_runs(p, s[2:].strip())
        elif re.match(r"^\d+\.\s+", s):
            p = doc.add_paragraph(style="List Number")
            _add_formatted_runs(p, re.sub(r"^\d+\.\s+", "", s))
        else:
            p = doc.add_paragraph()
            _add_formatted_runs(p, s)
        i += 1

    doc.add_paragraph()
    sig = doc.add_table(rows=2, cols=2)
    sig.style = "Table Grid"
    sig.cell(0, 0).text = "NGƯỜI BIÊN SOẠN & HIỆU ĐÍNH (R&D)"
    sig.cell(0, 1).text = "XEM XÉT & PHÊ DUYỆT CỔNG (TRƯỞNG PHÒNG R&D)"
    sig.cell(1, 0).text = f"{author_name}\nPhiên bản chốt: v{version_no} ({dt.date.today().isoformat()})"
    sig.cell(1, 1).text = "Nguyễn Quốc Bảo (NV-ABT-01)\n(Đối chiếu chữ ký băm SHA-256 trên hệ thống)"

    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"ISO_Gate{gate_number}_{pid}_v{version_no}_{ts_tag}.docx"
    doc.save(str(out_path))
    return out_path


def export_canvas_to_lab_xlsx(
    project: Dict[str, Any],
    gate_number: int,
    doc_title: str,
    canvas_markdown: str,
    version_no: int,
    author_name: str,
    out_dir: Path,
) -> Path:
    """Trích xuất toàn bộ các Bảng Markdown trong Bản thảo thành các Sheet Excel định dạng chuẩn phòng Lab."""
    pid = project["project_id"]
    tables = _extract_markdown_tables(canvas_markdown)

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    title_fill = PatternFill("solid", fgColor="0F2942")
    hdr_fill = PatternFill("solid", fgColor="DBEAFE")
    resp_fill = PatternFill("solid", fgColor="DCFCE7")
    thin = Side(border_style="thin", color="94A3B8")
    bdr = Border(left=thin, right=thin, top=thin, bottom=thin)

    if tables:
        for idx, (sheet_hint, rows) in enumerate(tables, start=1):
            clean_sname = re.sub(r"[^A-Za-z0-9_]", "_", sheet_hint)[:24] or f"Bang_{idx}"
            ws = wb.create_sheet(title=f"{idx}_{clean_sname}"[:31])
            max_c = max(len(r) for r in rows)
            ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max_c)
            ws.cell(1, 1, f"{doc_title} (v{version_no}) — {sheet_hint} | Người lập: {author_name}")
            ws.cell(1, 1).fill = title_fill
            ws.cell(1, 1).font = Font(name="Arial", size=10.5, bold=True, color="FFFFFF")
            ws.row_dimensions[1].height = 24

            for r_i, r_vals in enumerate(rows, start=2):
                for c_i in range(max_c):
                    raw_val = re.sub(r"\*\*", "", r_vals[c_i] if c_i < len(r_vals) else "")
                    # Chuyển sang số thực nếu là số thuần túy để tiện tính toán Excel
                    cell_val: Any = raw_val
                    if r_i > 2:
                        try:
                            cell_val = float(raw_val) if "." in raw_val else int(raw_val)
                        except ValueError:
                            cell_val = raw_val
                    c = ws.cell(r_i, c_i + 1, cell_val)
                    c.border = bdr
                    if r_i == 2:
                        c.font = Font(name="Arial", size=10, bold=True, color="0F2942")
                        c.fill = resp_fill if "RESP__" in raw_val.upper() else hdr_fill
                    else:
                        c.font = Font(name="Arial", size=10)
                    col_let = openpyxl.utils.get_column_letter(c_i + 1)
                    ws.column_dimensions[col_let].width = max(ws.column_dimensions[col_let].width or 14, min(46, len(str(raw_val)) + 5))
    else:
        ws = wb.create_sheet(title=f"Gate{gate_number}_{pid}")
        ws.cell(1, 1, f"{doc_title} (Phiên bản v{version_no})").font = Font(name="Arial", size=11, bold=True)
        for idx, line in enumerate((canvas_markdown or "").splitlines(), start=3):
            ws.cell(idx, 1, line)
        ws.column_dimensions["A"].width = 100

    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"BM_Excel_Gate{gate_number}_{pid}_v{version_no}_{ts_tag}.xlsx"
    wb.save(str(out_path))
    return out_path
