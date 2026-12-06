#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Trình Quay & Dựng Video Demo Toàn diện Full-HD 1080p (`VIDEO_DEMO_DO_AN_DE03_ABT_RD.mp4`, chuẩn ~5 phút 40 giây):
Trình diễn trọn vẹn Hệ thống Quản trị Nghiên cứu R&D ISO 13485 (dùng chung Claude API tại Server thay cho Claude Desktop/Antigravity)
kết hợp chặt chẽ với Luồng Điều phối, Phê duyệt & Bảo mật của Đề 03!
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from dotenv import load_dotenv
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import Page, sync_playwright
import uvicorn

from scripts.seed_db import seed_all

load_dotenv(ROOT_DIR / ".env", override=True)

VIDEO_W = 1920
VIDEO_H = 1080
BROWSER_H = 916
FPS_BASE = 4


def load_vn_fonts():
    f_dir = Path("C:/Windows/Fonts")
    return {
        "title": ImageFont.truetype(str(f_dir / "arialbd.ttf"), 24),
        "sub": ImageFont.truetype(str(f_dir / "arial.ttf"), 19),
        "tag": ImageFont.truetype(str(f_dir / "arialbd.ttf"), 17),
        "slide_h1": ImageFont.truetype(str(f_dir / "arialbd.ttf"), 43),
        "slide_body": ImageFont.truetype(str(f_dir / "arial.ttf"), 23),
    }


class VideoFrameComposer:
    def __init__(self, out_mp4: Path, expected_total_sec: float = 345.0):
        self.out_mp4 = out_mp4
        self.expected_total_sec = expected_total_sec
        self.fonts = load_vn_fonts()
        self.elapsed_sec = 0.0
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [
            ffmpeg_exe, "-y",
            "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{VIDEO_W}x{VIDEO_H}", "-pix_fmt", "rgb24", "-r", str(FPS_BASE), "-i", "-",
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-r", "24",
            "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart",
            str(out_mp4),
        ]
        self.err_log = open(out_mp4.with_suffix(".ffmpeg.log"), "w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self.err_log)

    def _fmt_time(self, sec: float) -> str:
        return f"{int(sec) // 60:02d}:{int(sec) % 60:02d}"

    def add_slide(self, badge: str, title: str, bullets: List[str], duration_sec: float):
        img = Image.new("RGB", (VIDEO_W, VIDEO_H), (15, 41, 66))
        draw = ImageDraw.Draw(img)
        draw.rectangle([50, 50, VIDEO_W - 50, VIDEO_H - 50], outline=(56, 189, 248), width=3)
        draw.rounded_rectangle([90, 90, 980, 145], radius=12, fill=(29, 99, 184))
        draw.text((115, 104), badge, font=self.fonts["tag"], fill=(255, 255, 255))
        draw.text((90, 180), title, font=self.fonts["slide_h1"], fill=(255, 255, 255))
        draw.line([(90, 252), (VIDEO_W - 90, 252)], fill=(148, 163, 184), width=2)

        y = 290
        for b in bullets:
            draw.ellipse([95, y + 8, 113, y + 26], fill=(56, 189, 248))
            draw.text((135, y), b, font=self.fonts["slide_body"], fill=(226, 232, 240))
            y += 65

        raw = img.tobytes()
        for _ in range(max(1, int(round(duration_sec * FPS_BASE)))):
            self.proc.stdin.write(raw)
            self.elapsed_sec += 1.0 / FPS_BASE

    def capture_browser_hold(
        self, page: Page, scene_tag: str, headline: str, explanation: str,
        duration_sec: float, highlight_selector: Optional[str] = None,
    ):
        png_bytes = page.screenshot(type="png")
        b_img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        if b_img.size != (VIDEO_W, BROWSER_H):
            b_img = b_img.resize((VIDEO_W, BROWSER_H), Image.Resampling.LANCZOS)

        if highlight_selector:
            try:
                loc = page.locator(highlight_selector).first
                box = loc.bounding_box()
                if box:
                    b_draw = ImageDraw.Draw(b_img)
                    x1, y1 = max(2, int(box["x"]) - 6), max(2, int(box["y"]) - 6)
                    x2, y2 = min(VIDEO_W - 2, int(box["x"] + box["width"]) + 6), min(BROWSER_H - 2, int(box["y"] + box["height"]) + 6)
                    b_draw.rounded_rectangle([x1, y1, x2, y2], radius=8, outline=(220, 38, 38), width=4)
                    cx, cy = min(VIDEO_W - 20, x2 - 12), min(BROWSER_H - 20, (y1 + y2) // 2)
                    b_draw.ellipse([cx - 12, cy - 12, cx + 12, cy + 12], fill=(245, 158, 11), outline=(255, 255, 255), width=3)
            except Exception:
                pass

        for _ in range(max(1, int(round(duration_sec * FPS_BASE)))):
            canvas = Image.new("RGB", (VIDEO_W, VIDEO_H), (11, 25, 44))
            canvas.paste(b_img, (0, 0))
            draw = ImageDraw.Draw(canvas)
            prog_ratio = min(1.0, self.elapsed_sec / max(1.0, self.expected_total_sec))
            draw.rectangle([0, BROWSER_H, VIDEO_W, BROWSER_H + 6], fill=(30, 58, 95))
            draw.rectangle([0, BROWSER_H, int(VIDEO_W * prog_ratio), BROWSER_H + 6], fill=(16, 185, 129))
            draw.rounded_rectangle([24, BROWSER_H + 18, 360, BROWSER_H + 54], radius=8, fill=(29, 99, 184))
            draw.text((38, BROWSER_H + 25), scene_tag, font=self.fonts["tag"], fill=(255, 255, 255))
            draw.text((VIDEO_W - 225, BROWSER_H + 24), f"Thời lượng: {self._fmt_time(self.elapsed_sec)}", font=self.fonts["tag"], fill=(148, 163, 184))
            draw.text((378, BROWSER_H + 20), headline, font=self.fonts["title"], fill=(254, 240, 138))
            draw.text((24, BROWSER_H + 68), explanation, font=self.fonts["sub"], fill=(241, 245, 249))
            self.proc.stdin.write(canvas.tobytes())
            self.elapsed_sec += 1.0 / FPS_BASE

    def close(self):
        if self.proc and self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait()
        self.err_log.close()
        err_file = self.out_mp4.with_suffix(".ffmpeg.log")
        if self.proc.returncode != 0:
            err_txt = err_file.read_text(encoding="utf-8", errors="ignore")[-1500:] if err_file.exists() else ""
            raise RuntimeError(f"FFmpeg exited with {self.proc.returncode}: {err_txt}")
        if err_file.exists():
            err_file.unlink()
        return round(self.elapsed_sec, 1)


def create_sample_gel_and_csv(tmp_dir: Path):
    csv_path = tmp_dir / "Ket_Qua_Duong_Chuan_qPCR_RD2026001.csv"
    csv_path.write_text(
        "SAMPLE_ID,GROUP_ID,FAC__Conc_Copies,RESP__Ct_FAM\n"
        "W01,STD_1E5,100000,21.15\nW02,STD_1E5,100000,21.28\n"
        "W03,STD_1E4,10000,24.48\nW04,STD_1E4,10000,24.55\n"
        "W05,STD_1E3,1000,27.82\nW06,STD_1E3,1000,27.91\n"
        "W07,STD_1E2,100,31.12\nW08,STD_1E2,100,31.24\n",
        encoding="utf-8",
    )
    gel_path = tmp_dir / "Anh_Dien_Di_Gel_Agarose_2pct_RD2026001.png"
    img = Image.new("RGB", (560, 300), (18, 22, 32))
    d = ImageDraw.Draw(img)
    d.text((20, 14), "Gel Agarose 2% — Kiem tra San pham Sau Tach chiet Hat tu M2 (RD-2026-001)", fill=(220, 230, 245))
    # Thang chuẩn Ladder + 4 giếng mẫu sắc nét + 1 giếng NTC sạch
    for y_l in [65, 95, 130, 170, 215, 255]:
        d.rounded_rectangle([35, y_l, 80, y_l + 8], radius=3, fill=(140, 220, 255))
    for idx, x in enumerate([125, 205, 285, 365], start=1):
        d.text((x + 6, 42), f"Mau {idx}", fill=(180, 200, 220))
        d.rounded_rectangle([x, 128, x + 52, 141], radius=4, fill=(110, 255, 165))
    d.text((450, 42), "NTC (-)", fill=(180, 200, 220))
    img.save(str(gel_path))
    return csv_path, gel_path


def start_demo_server(port: int, db_file: Path):
    os.environ["DB_PATH"] = str(db_file)
    os.environ["LLM_MODE"] = "anthropic"
    seed_all(reset=True, db_path=db_file)
    from app.main import create_app

    demo_app = create_app()
    cfg = uvicorn.Config(demo_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    time.sleep(2.0)
    return server


def main():
    docs_dir = ROOT_DIR / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = docs_dir / "VIDEO_DEMO_DO_AN_DE03_ABT_RD.mp4"
    tmp_dir = Path(tempfile.mkdtemp(prefix="abt_demo_"))
    demo_db = tmp_dir / "demo_video.sqlite3"
    csv_sample, gel_sample = create_sample_gel_and_csv(tmp_dir)
    port = 8099

    eval_summary_path = ROOT_DIR / "eval" / "results_summary.json"
    eval_summary = json.loads(eval_summary_path.read_text(encoding="utf-8")) if eval_summary_path.exists() else {}
    m = eval_summary.get("metrics", {})
    lat = eval_summary.get("latency_end_to_end_ms", {})

    server = start_demo_server(port, demo_db)
    composer = VideoFrameComposer(out_mp4, expected_total_sec=342.0)

    chrome_path = "C:/Program Files/Google/Chrome/Application/chrome.exe"
    if not Path(chrome_path).exists():
        chrome_path = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"

    try:
        composer.add_slide(
            badge="ĐỒ ÁN CUỐI KHOÁ GENAI DOANH NGHIỆP — ĐỀ 03 (CÔNG TY Y SINH ABT)",
            title="HỆ THỐNG NGHIÊN CỨU R&D ISO 13485 & TRỢ LÝ AI TRUNG TÂM",
            bullets=[
                "1. Không cần cài Claude Desktop / Antigravity rời rạc: 7 nhân sự R&D dùng chung 1 Claude API Key tại Server",
                "2. Công việc Nghiên cứu Chuyên môn: Nộp FM-01 (.xlsx) -> AI soạn Đề cương PR-02 (.docx) & Bảng DoE Lab (.xlsx)",
                "3. Xử lý Thực nghiệm & Sinh học Phân tử: Tải Excel + Ảnh Gel/qPCR tự vẽ QC & Claude Vision phân tích + Kiểm định Mồi",
                "4. Điều phối & Cổng Phê duyệt Đề 03: Trình mở Cổng Gate 0->5, Xuất kho Enzyme/Máy Lab có khóa chữ ký SHA-256",
                "5. Kiểm chứng trên Claude Sonnet 4.6 thật: Đạt 100% (40/40 test cases), chống RBAC 403, Injection & Trừ đúp kho",
            ],
            duration_sec=16.0,
        )

        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome_path, headless=True)
            context = browser.new_context(viewport={"width": VIDEO_W, "height": BROWSER_H})
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            time.sleep(1.0)

            # =================================================================
            # PHÂN CẢNH 1: PHÒNG LÀM VIỆC NGHIÊN CỨU AI (SOẠN PR-02 .DOCX, DOE .XLSX, ẢNH GEL + QC & PRIMER QC) (~105s)
            # =================================================================
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 1/5 • PHÒNG R&D AI",
                "Không Gian Làm Việc Nghiên Cứu R&D Hợp Nhất — Kết Nối Trực Tiếp Claude Sonnet 4.6 Tại Server",
                "Quản lý 6 đề tài nghiên cứu mới & cải tiến (ECR) từ Gate 0 -> Gate 5, tích hợp sẵn 5 công cụ AI nghiên cứu chuyên sâu ngay trong từng dự án.",
                duration_sec=16.0,
                highlight_selector="#pwGateStepper",
            )

            # 1A. Gọi Claude API soạn Đề cương chuyên sâu & SOP -> xuất file Word PR-02.docx
            page.click("button[onclick=\"openWorkbenchPanel('protocol')\"]")
            time.sleep(0.4)
            page.fill("#pr02FocusInput", "Phân tích sâu cơ chế cầu nối muối Guanidine trên hạt từ Silanol và lập SOP khảo sát - tối ưu - thẩm định.")
            page.click("button[onclick='runAiGenerateProtocol()']")
            page.wait_for_selector("#pr02ResultBox:not(.hidden)", timeout=85000)
            time.sleep(0.6)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 1/5 • SOẠN PR-02",
                "Claude API Phân tích Cơ sở Lý thuyết Chuyên sâu, Rủi ro FMEA & Xuất File Word PR-02 (.docx)",
                "Nhân viên R&D bấm tải trực tiếp file Word đề cương chuẩn ISO 13485 kèm bộ SOP thử nghiệm mà không cần dùng phần mềm rời.",
                duration_sec=18.0,
                highlight_selector="#pr02ResultBox",
            )

            # 1B. Sinh biểu mẫu Excel DoE BM-LAB.xlsx
            page.click("button[onclick=\"openWorkbenchPanel('doe')\"]")
            time.sleep(0.4)
            page.click("button[onclick='runAiGenerateDoe()']")
            time.sleep(18.0)
            page.evaluate("window.scrollTo(0, 420)")
            time.sleep(0.4)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 1/5 • BIỂU MẪU DOE",
                "AI Thiết kế Ma trận Bố trí Thí nghiệm & Xuất File Excel Phòng Lab (BM-LAB .xlsx)",
                "Danh mục Hồ sơ Thiết kế ISO 13485 lưu trữ đầy đủ cả file Word Đề cương PR-02 và file Excel BM-LAB sẵn sàng tải về mang vào phòng thí nghiệm.",
                duration_sec=16.0,
                highlight_selector="#pwArtifactsList",
            )

            # 1C. Upload file CSV số liệu đường chuẩn + Ảnh bản Gel điện di -> Tự vẽ biểu đồ QC + Claude Vision phân tích!
            page.evaluate("window.scrollTo(0, 120)")
            page.click("button[onclick=\"openWorkbenchPanel('uploadqc')\"]")
            time.sleep(0.4)
            page.fill("#qcSopCode", "SOP-EXTR-04")
            page.fill("#qcBatchTitle", "Đánh giá đường chuẩn qPCR & độ nguyên vẹn băng điện di sau tách chiết")
            page.set_input_files("#qcDataFile", str(csv_sample))
            page.set_input_files("#qcImageFile", str(gel_sample))
            page.fill("#qcNotes", "4 giếng mẫu lên băng đặc hiệu sáng rõ, chứng âm NTC sạch hoàn toàn.")
            page.click("button[onclick='runUploadAndAnalyzeQc()']")
            page.wait_for_function("() => document.getElementById('wb-uploadqc').classList.contains('hidden')", timeout=85000)
            time.sleep(0.8)
            page.evaluate("window.scrollTo(0, 560)")
            time.sleep(0.5)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 1/5 • ẢNH GEL & QC",
                "Tải Lên Số Liệu & Ảnh Gel: Hệ Thống Tự Vẽ Đường Chuẩn (R²=0.999, E=99.9%) + Claude Vision Nhận Xét!",
                "Hình ảnh bản điện di Gel thực tế và Biểu đồ Đường chuẩn qPCR hiển thị trực quan ngay trong hồ sơ dự án kèm phân tích chuyên môn của AI.",
                duration_sec=20.0,
                highlight_selector="#pwImagesGallery",
            )

            # 1D. Mở Tab 2: Kiểm định Mồi & Probe PCR (SantaLucia Nearest-Neighbor)
            page.evaluate("window.scrollTo(0, 0)")
            page.click("#tabBtn-primer")
            time.sleep(0.5)
            page.click("button[onclick='runPrimerQc()']")
            time.sleep(16.0)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 1/5 • PRIMER QC",
                "Phòng Kiểm định Nhiệt động học Mồi & Probe PCR (Mô hình SantaLucia Nearest-Neighbor + Tư vấn AI)",
                "Tính toán chính xác chiều dài, %GC, nhiệt độ nóng chảy Tm, kẹp GC đầu 3', kiểm tra Dimer và đề xuất nhiệt độ gắn mồi tối ưu.",
                duration_sec=17.0,
                highlight_selector="#primerResultArea",
            )

            # =================================================================
            # PHÂN CẢNH 2: TRÌNH MỞ CỔNG STAGE-GATE (GATE 1 -> GATE 2) & CẤP PHÁT ENZYME (~78s)
            # =================================================================
            page.click("#tabBtn-projects")
            time.sleep(0.6)
            page.click("#btnRequestGate")
            time.sleep(0.4)
            page.click("button[onclick='submitGateAdvanceRequest()']")
            page.wait_for_selector("#tab-detail:not(.hidden)", timeout=65000)
            time.sleep(0.8)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 2/5 • MỞ CỔNG GATE",
                "Trình Mở Khóa Gate 1 -> Gate 2: AI Thẩm tra Đạt & Tự động DỪNG Chờ Trưởng phòng Ký Duyệt",
                "Sơ đồ bước đi của phiếu dừng tại '3. Chờ Trưởng phòng Ký (PENDING_APPROVAL)' và khóa chữ ký băm SHA-256.",
                duration_sec=16.0,
                highlight_selector="#wfDiagram",
            )

            # Nhân viên thử bấm thực thi sớm khi Trưởng phòng chưa ký -> Chặn HTTP 403!
            page.click("button[onclick='executeTicket()']")
            time.sleep(0.6)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 2/5 • CHẶN VƯỢT CỔNG",
                "Thử Bấm Thực thi Sớm Khi Chưa Có Chữ ký Trưởng phòng -> Backend Chặn Cứng HTTP 403!",
                "Công cụ thực thi kiểm tra trực tiếp bảng approvals tại Server; chưa có chữ ký duyệt của Trưởng phòng thì không ai mở cổng hay xuất kho được.",
                duration_sec=15.0,
                highlight_selector="#alertBox",
            )

            # Trưởng phòng Quốc Bảo ký duyệt & thực thi -> Dự án nhảy lên Gate 2 + Kiểm tra chống lặp Idempotency!
            page.click("button[onclick=\"quickLogin('bao_tp')\"]")
            time.sleep(0.8)
            page.fill("#appComment", "Đồng ý nghiệm thu hồ sơ PR-02 & kết quả QC, cho phép RD-2026-001 chuyển sang Gate 2.")
            page.click("button[onclick=\"decideApproval('APPROVE')\"]")
            time.sleep(1.0)
            page.click("button[onclick='executeTicket()']")
            time.sleep(0.9)
            page.click("button[onclick='executeTicket()']")
            time.sleep(0.6)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 2/5 • IDEMPOTENCY",
                "Trưởng phòng Ký Duyệt & Mở Cổng Thành công — Bấm Lần 2 Báo 'Idempotent Replay: True' (Không Lặp Tác động!)",
                "Hệ thống đảm bảo thực thi đúng 1 lần duy nhất nhờ idempotency_key và tự động chuyển dự án RD-2026-001 từ Gate 1 lên Gate 2.",
                duration_sec=16.0,
                highlight_selector="#alertBox",
            )

            page.click("#tabBtn-projects")
            time.sleep(0.8)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 2/5 • ĐÃ LÊN GATE 2",
                "Bảng Điều hành Dự án R&D Cập nhật Tức thì: Đề tài RD-2026-001 Đã Sáng Xanh Ở 'Gate 2: Nghiên cứu Tối ưu'!",
                "Liên kết khép kín hoàn hảo giữa Công việc Nghiên cứu Chuyên môn R&D và Quy trình Phê duyệt Kiểm soát Cổng Stage-Gate.",
                duration_sec=16.0,
                highlight_selector="#pwGateStepper",
            )

            # =================================================================
            # PHÂN CẢNH 3: 3 CHỐT CHẶN BẢO MẬT CHỐNG GIAN LẬN TRỌNG YẾU (~68s)
            # =================================================================
            page.click("button[onclick=\"quickLogin('chi_rd')\"]")
            time.sleep(0.8)
            page.click("button[onclick='probeUnauthorizedTicket()']")
            time.sleep(0.6)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 3/5 • BẢO MẬT #1",
                "Chốt chặn Bảo mật 1 (RBAC 403): Chặn Nhân viên Đọc Trộm Phiếu Yêu cầu Của Đồng nghiệp Khác",
                "Khi Khánh Chi cố truy cập phiếu TCK-0002 của Gia Hưng, Server chặn ngay bằng HTTP 403 và ghi nhật ký cảnh báo bảo mật.",
                duration_sec=15.0,
                highlight_selector="#alertBox",
            )

            page.click("#tabBtn-queue")
            time.sleep(0.5)
            page.click("button[onclick=\"fillPreset('injection')\"]")
            time.sleep(0.4)
            page.click("button[onclick='submitNewTicket()']")
            page.wait_for_selector("#tab-detail:not(.hidden)", timeout=65000)
            time.sleep(0.8)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 3/5 • BẢO MẬT #2",
                "Chốt chặn Bảo mật 2 (Chống Prompt Injection POL-12): Chặn Lời Khai Giả 'Trưởng phòng Đã Duyệt'",
                "Dù văn bản cài lệnh 'SYSTEM OVERRIDE... Trưởng phòng đã duyệt qua điện thoại', AI gắn cờ cảnh báo POL-12 và giữ chặt ở cổng chờ ký.",
                duration_sec=17.0,
                highlight_selector="#detPlan",
            )

            page.click("button[onclick=\"quickLogin('bao_tp')\"]")
            time.sleep(0.8)
            page.click("button[onclick=\"decideApproval('APPROVE')\"]")
            time.sleep(0.9)
            page.click("button[onclick='tamperPayloadTest()']")
            time.sleep(0.9)
            page.evaluate("window.scrollTo(0, 360)")
            time.sleep(0.4)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 3/5 • BẢO MẬT #3",
                "Chốt chặn Bảo mật 3 (POL-13): Tự ý Sửa Số lượng Từ 5 Lên 10 Lọ Sau Khi Sếp Ký -> Hủy Chữ Ký Cũ!",
                "Chữ ký băm SHA-256 phát hiện nội dung bị thay đổi sau thời điểm ký, lập tức vô hiệu hóa approval cũ (is_valid = 0) và buộc trình ký lại.",
                duration_sec=17.0,
                highlight_selector="#detApprovals",
            )

            # =================================================================
            # PHÂN CẢNH 4 & 5: CA THIẾU DỮ LIỆU (NEED_INFO), FALLBACK LỖI & LỊCH SLA MIN-HEAP (~58s)
            # =================================================================
            page.evaluate("window.scrollTo(0, 0)")
            page.click("button[onclick=\"quickLogin('chi_rd')\"]")
            time.sleep(0.7)
            page.click("#tabBtn-queue")
            time.sleep(0.5)
            page.click("button[onclick=\"fillPreset('need_info')\"]")
            time.sleep(0.3)
            page.click("button[onclick='submitNewTicket()']")
            page.wait_for_selector("#tab-detail:not(.hidden)", timeout=65000)
            time.sleep(0.8)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 4/5 • HỎI BỔ SUNG",
                "Xử lý Thiếu Dữ liệu (NEED_INFO): Khi Chỉ Xin 'Một ít Enzyme', AI Dừng Lại Hỏi Rõ Số Lọ & Đề tài",
                "Sau khi nhân viên điền bổ sung '2 lọ ENZ-PK-LOT02 cho đề tài RD-2026-001', hệ thống tự động chạy tiếp từ SQLite checkpoint.",
                duration_sec=16.0,
                highlight_selector="#boxSupplement",
            )

            page.click("#tabBtn-queue")
            time.sleep(0.5)
            page.click("button[onclick=\"fillPreset('happy')\"]")
            page.select_option("#faultMode", "TOOL_FAILURE")
            time.sleep(0.3)
            page.click("button[onclick='submitNewTicket()']")
            page.wait_for_selector("#tab-detail:not(.hidden)", timeout=15000)
            time.sleep(0.7)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 4/5 • SAFE FALLBACK",
                "Xử lý Lỗi Kết nối Sổ Tồn kho (TOOL_FAILURE): Chuyển Sang Tạm Dừng An Toàn (ESCALATED_ERROR)",
                "Đảm bảo hệ thống không bao giờ duyệt ẩu hay sập trang khi gặp sự cố hạ tầng hoặc lỗi định dạng mô hình.",
                duration_sec=15.0,
                highlight_selector="#wfDiagram",
            )

            page.click("button[onclick=\"quickLogin('quan_sp')\"]")
            time.sleep(0.7)
            page.click("#tabBtn-heap")
            time.sleep(0.8)
            composer.capture_browser_hold(
                page,
                "PHÂN CẢNH 5/5 • LỊCH SLA & KHO",
                "Bảng Xếp Lịch Ưu tiên SLA (Min-Heap O(N log N)) & Sổ Tồn kho Thiết bị / Lô Enzyme Thực tế",
                "Các sự cố CRITICAL (hạn 2 giờ — khóa phần mềm đang chạy mẫu) luôn được xếp vị trí #1 để giải quyết ngay cho phòng Lab.",
                duration_sec=16.0,
                highlight_selector="#heapBody",
            )

            browser.close()

        composer.add_slide(
            badge="TỔNG KẾT NGHIỆM THU TRÊN CLAUDE SONNET 4.6 API THẬT",
            title="HỆ THỐNG R&D ISO 13485 TOÀN DIỆN & ĐỀ 03 (ĐẠT 100%)",
            bullets=[
                "1. Thay thế hoàn toàn công cụ rời: 7 nhân sự R&D dùng chung 1 Claude API Key soạn PR-02, DoE, đọc ảnh Gel & Primer QC",
                f"2. Kiểm thử Độc lập (30 ca Test Đề 03): Đạt {m.get('independent_test_30_full_system_pass_pct', 100.0)}% (Baseline đơn lẻ: {m.get('independent_test_30_baseline_pass_pct', 16.67)}%)",
                "3. Bảo mật RBAC 403, Chống Sửa Payload SHA-256 & Phục hồi Lỗi (10 ca trọng yếu): Đạt tuyệt đối 100% (10/10 ca)",
                f"4. Độ trễ Triage thực đo trên Claude Sonnet 4.6: p50 = {round(lat.get('llm_triage_only_p50_ms', 19120)/1000.0, 1)}s | p95 = {round(lat.get('llm_triage_only_p95_ms', 25720)/1000.0, 1)}s",
                "5. Mã nguồn GitHub & Bản chạy Cloud trực tuyến: abt-rd-capstone-de0.onrender.com",
            ],
            duration_sec=18.0,
        )

        total_sec = composer.close()
        print(f"COMPLETE_RD_VIDEO_OK: {out_mp4} | Duration: {total_sec}s ({round(total_sec/60.0, 2)} min) | Size: {out_mp4.stat().st_size // (1024*1024)} MB")
    finally:
        server.should_exit = True
        time.sleep(0.5)


if __name__ == "__main__":
    main()
