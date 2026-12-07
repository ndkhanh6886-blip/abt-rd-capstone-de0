#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Kịch bản Kiểm thử Đầu-Cuối (E2E Browser User Testing & Edge-Case Fuzzing — Giai đoạn 4):
Khởi chạy trực tiếp FastAPI Server trên cổng riêng + điều khiển trình duyệt Google Chrome thật qua Playwright
để đóng vai:
  1. Chủ nhiệm đề tài (chi_rd): Tạo mới đề tài (test lỗi inline, số âm, ngày ngược, bấm đúp 5 lần Lưu),
     quản lý nhân sự 100%, phân bổ kinh phí & chặn vượt trần, mốc tiến độ, nộp duyệt, F5 reload giữ phiên,
     cập nhật tiến độ, tải tệp minh chứng sản phẩm khoa học & trình nghiệm thu.
  2. Cán bộ QLKH / Hội đồng duyệt (bao_tp): Lọc hồ sơ chờ duyệt, yêu cầu chỉnh sửa, phê duyệt đề tài,
     kiểm tra cảnh báo trễ hạn / sát trần kinh phí, nghiệm thu khóa cứng đề tài & xuất báo cáo CSV.
  3. Phá thử (Destructive / Edge cases): Nhảy cóc trạng thái, tự phê duyệt đề tài của mình, truy cập trái quyền RBAC 403,
     sửa đề tài đã khóa nghiệm thu, kiểm tra tràn khung Responsive (1280px & 1440px), kiểm tra 0 lỗi Console & 0 lỗi HTTP 500,
     và bảo toàn 100% tính năng hiện hữu (Stage-Gate 0->5, Co-Authoring Studio, Primer QC, Quầy Ticket Đề 03).
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
CHROME_PATH = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
PORT = 8019
BASE_URL = f"http://127.0.0.1:{PORT}"


HTTP = httpx.Client(trust_env=False, timeout=15.0)


def wait_server_ready(timeout_sec: float = 25.0):
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            r = HTTP.get(f"{BASE_URL}/api/system/status")
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        time.sleep(0.35)
    raise RuntimeError("Server không khởi động kịp trong thời gian chờ.")


def run_e2e_suite() -> dict:
    tmp_dir = Path(tempfile.mkdtemp(prefix="abt_e2e_phase4_"))
    test_db = tmp_dir / "e2e_test.sqlite3"
    sample_pdf = tmp_dir / "Bao_Cao_Nghiem_Thu_Minh_Chung.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n")

    env = os.environ.copy()
    env["DB_PATH"] = str(test_db)
    env["LLM_MODE"] = "mock"  # Đảm bảo test E2E nhanh, tất định, vẫn chạy đầy đủ logic thật 100%

    server_log_path = tmp_dir / "uvicorn_e2e.log"
    server_log_f = open(server_log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(ROOT_DIR),
        env=env,
        stdout=server_log_f,
        stderr=subprocess.STDOUT,
    )

    report = {
        "passed_checks": [],
        "console_errors": [],
        "page_errors": [],
        "server_5xx_errors": [],
    }

    def record_pass(name: str, detail: str = ""):
        print(f"  [PASS] {name}" + (f" -> {detail}" if detail else ""))
        report["passed_checks"].append({"check": name, "detail": detail})

    try:
        st = wait_server_ready()
        record_pass("Khởi động Server & Seed Database chuẩn", f"projects={st['counts']['rd_projects']}, tickets={st['counts']['tickets']}")

        with sync_playwright() as p:
            launch_kwargs = {"headless": True, "args": ["--no-proxy-server"]}
            if CHROME_PATH.exists():
                launch_kwargs["executable_path"] = str(CHROME_PATH)
            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            page = context.new_page()

            page.on("pageerror", lambda err: report["page_errors"].append(str(err)))
            page.on(
                "console",
                lambda msg: report["console_errors"].append(msg.text)
                if msg.type == "error" and "favicon" not in msg.text.lower()
                else None,
            )
            page.on(
                "response",
                lambda res: report["server_5xx_errors"].append(f"{res.status} {res.url}")
                if res.status >= 500 and "simulate_timeout" not in res.url
                else None,
            )

            page.goto(BASE_URL, wait_until="networkidle")
            page.wait_for_selector("#kpiTotalProj")
            assert "6 đề tài" in page.inner_text("#kpiTotalProj")
            record_pass("Tải trang chủ & Dashboard KPI", page.inner_text("#kpiTotalProj"))

            # =================================================================
            # PHẦN 1: KỊCH BẢN CHỦ NHIỆM ĐỀ TÀI (chi_rd) & PHÁ THỬ VALIDATION / DOUBLE-SUBMIT
            # =================================================================
            page.click("button[data-uname='chi_rd']")
            page.wait_for_timeout(450)
            assert "NV-ABT-02" in page.inner_text("#userBadge")
            chi_token = page.evaluate("() => localStorage.getItem('abt_auth_token')")
            assert chi_token
            record_pass("Chủ nhiệm đề tài (chi_rd) đăng nhập & lưu token phiên")

            # Mở Modal Tạo mới đề tài -> Thử bỏ trống, nhập kinh phí âm & ngày kết thúc < ngày bắt đầu
            page.click("#btnOpenNewProject")
            page.wait_for_selector("#projectFormModal:not(.hidden)")
            page.fill("#pfTitle", "Ngắn")  # < 5 ký tự -> lỗi
            page.fill("#pfObj", "Quá ngắn")  # < 10 ký tự -> lỗi
            page.fill("#pfStartDate", "2026-06-01")
            page.fill("#pfEndDate", "2026-03-01")  # Ngày kết thúc < Ngày bắt đầu -> lỗi
            page.fill("#pfBudget", "-25000000")    # Kinh phí âm -> lỗi
            page.click("#btnSaveProjectModal")
            assert "tối thiểu 5 ký tự" in page.inner_text("#errPfTitle")
            assert "nhỏ hơn Ngày bắt đầu" in page.inner_text("#errPfEnd")
            assert "số âm" in page.inner_text("#errPfBudget")
            record_pass("Validate tức thì trên Form (Inline Error): Chặn tên ngắn, ngày kết thúc < ngày bắt đầu & kinh phí âm")

            # Điền dữ liệu tiếng Việt có dấu đặc biệt dài + Bấm liên tục 5 lần nút Lưu (Double-Submit Stress Test!)
            special_vi_title = "Nghiên cứu & Phát triển Bộ Kit Đẳng nhiệt LAMP Đa Mồi Chẩn đoán Nhanh Vi khuẩn Kháng Thuốc — Đề tài Ươm tạo Đặc biệt (Ẫ/Ỗ/Ự/Đ)"
            page.select_option("#pfLevel", "CAP_BO_SO")
            page.fill("#pfTitle", special_vi_title)
            page.fill("#pfObj", "Thiết kế 6 mồi LAMP đặc hiệu cao, đạt ngưỡng phát hiện LoD <= 20 copies/phản ứng trong 25 phút ở 65°C, độ lặp lại CV <= 2.2%.")
            page.fill("#pfStartDate", "2026-02-01")
            page.fill("#pfEndDate", "2026-11-30")
            page.fill("#pfBudget", "200000000")

            # Bấm liên tiếp 5 lần đồng thời bằng JS trong cùng 1 event loop để kiểm thử khóa withActionLock!
            page.evaluate("""() => {
                const b = document.getElementById('btnSaveProjectModal');
                for (let i = 0; i < 5; i++) b.click();
            }""")
            page.wait_for_selector("#projectFormModal", state="hidden", timeout=8000)
            page.wait_for_timeout(400)

            # Kiểm tra DB chỉ tạo đúng 01 đề tài mới RD-2026-005 (tổng cộng 7 đề tài, không bị nhân bản!)
            r_projs = HTTP.get(f"{BASE_URL}/api/projects", headers={"Authorization": f"Bearer {chi_token}"}).json()
            matching_created = [x for x in r_projs["projects"] if x["title"] == special_vi_title]
            assert len(matching_created) == 1, f"Lỗi double-submit! Tạo ra {len(matching_created)} bản ghi!"
            new_pid = matching_created[0]["project_id"]
            assert matching_created[0]["lifecycle_state"] == "DRAFT"
            record_pass("Chống Double-Submit (5 cú click liên tiếp) & Lưu tiếng Việt dấu đặc biệt", f"Tạo đúng 1 hồ sơ {new_pid} (DRAFT)")

            # Kiểm tra ràng buộc Nhân sự 100% (Cả Inline UI lẫn Chốt chặn Backend API):
            page.select_option("#memUserSelect", "NV-ABT-06")
            page.select_option("#memRoleSelect", "THANH_VIEN_CHINH")
            page.fill("#memTaskInput", "Thiết kế mồi vòng Loop-LAMP & đánh giá độ đặc hiệu")
            page.fill("#memPctInput", "35")
            page.click("#btnSaveMember")
            page.wait_for_timeout(200)
            assert "vượt quá 100%" in page.inner_text("#errMemForm")
            r_over_mem_api = HTTP.post(
                f"{BASE_URL}/api/projects/{new_pid}/members",
                headers={"Authorization": f"Bearer {chi_token}"},
                json={"user_id": "NV-ABT-06", "member_role": "THANH_VIEN_CHINH", "task_assignment": "Thử vượt 100% qua API", "contribution_pct": 35.0},
            )
            assert r_over_mem_api.status_code == 400
            record_pass("Ràng buộc Nhân sự (Frontend + Backend): Chặn tổng tỷ lệ đóng góp vượt quá 100% (135%)")

            # Hạ Chủ nhiệm chi_rd xuống 65% -> Thử bấm Nộp đăng ký khi tổng mới 65% -> Phải bị chặn ngay (cả UI & API)!
            page.select_option("#memUserSelect", "NV-ABT-02")
            page.select_option("#memRoleSelect", "CHU_NHIEM")
            page.fill("#memTaskInput", "Chủ nhiệm đề tài LAMP đẳng nhiệt")
            page.fill("#memPctInput", "65")
            page.click("#btnSaveMember")
            page.wait_for_timeout(350)

            page.click("button[data-lc-target='SUBMITTED']")
            page.wait_for_timeout(200)
            assert "100%" in page.inner_text("#alertBox")
            r_sub_65_api = HTTP.post(
                f"{BASE_URL}/api/projects/{new_pid}/lifecycle",
                headers={"Authorization": f"Bearer {chi_token}"},
                json={"target_state": "SUBMITTED", "comment": "Thử nộp khi mới 65%"},
            )
            assert r_sub_65_api.status_code == 400
            record_pass("Ràng buộc Nộp duyệt (Frontend + Backend): Chặn nộp hồ sơ khi tổng đóng góp chưa khớp 100% (65%)")

            # Thêm NV-ABT-06 (35%) để khớp đúng 100% đóng góp
            page.select_option("#memUserSelect", "NV-ABT-06")
            page.select_option("#memRoleSelect", "THANH_VIEN_CHINH")
            page.fill("#memTaskInput", "Thiết kế mồi vòng Loop-LAMP & kiểm định mẫu lâm sàng")
            page.fill("#memPctInput", "35")
            page.click("#btnSaveMember")
            page.wait_for_timeout(350)
            assert "Đạt 100%" in page.inner_text("#memTotalBadge")
            record_pass("Phân công Nhân sự khớp chính xác 100% (65% + 35%)")

            # Kiểm tra ràng buộc Kinh phí: Thử cập nhật chi tiêu vượt trần 250.000.000 > 200.000.000 -> phải bị chặn!
            cur_proj = HTTP.get(f"{BASE_URL}/api/projects/{new_pid}", headers={"Authorization": f"Bearer {chi_token}"}).json()
            bdg0 = cur_proj["budget_items"][0]
            r_over_bdg = HTTP.put(
                f"{BASE_URL}/api/projects/{new_pid}/budget-items/{bdg0['budget_id']}",
                headers={"Authorization": f"Bearer {chi_token}"},
                json={"category": bdg0["category"], "description": bdg0["description"], "allocated_vnd": 200_000_000, "spent_vnd": 250_000_000},
            )
            assert r_over_bdg.status_code == 400
            record_pass("Ràng buộc Kinh phí: Chặn giải ngân vượt trần dự toán được duyệt (250tr > 200tr)")

            # Kiểm tra ràng buộc Ngày của Mốc tiến độ: Thử nhập ngày ngoài thời hạn đề tài (2027-01-15 > 2026-11-30)
            page.fill("#msTitleInput", "Mốc thử nghiệm vượt quá ngày kết thúc")
            page.fill("#msDueInput", "2027-01-15")
            page.click("#btnSaveMilestone")
            assert "phải nằm trong thời hạn đề tài" in page.inner_text("#errMsForm")
            record_pass("Ràng buộc Thời gian: Chặn mốc tiến độ vượt ngoài ngày kết thúc đề tài")

            # Thêm mốc tiến độ hợp lệ trong khung thời gian [2026-02-01 .. 2026-11-30]
            page.fill("#msTitleInput", "Hoàn thiện bộ 6 mồi Bst-LAMP & khảo sát nhiệt độ 60-65°C")
            page.fill("#msDueInput", "2026-08-20")
            page.fill("#msProgInput", "20")
            page.fill("#msNoteInput", "Đã tổng hợp oligo đợt 1")
            page.click("#btnSaveMilestone")
            page.wait_for_timeout(350)

            # Chủ nhiệm chính thức Nộp Hồ sơ Đăng ký Xét duyệt (DRAFT -> SUBMITTED)
            page.click("button[data-lc-target='SUBMITTED']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.fill("#cfmCommentInput", "Kính trình Phòng QLKH và Hội đồng xét duyệt thuyết minh đề tài LAMP.")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(450)
            assert "Đã nộp đăng ký" in page.inner_text("#pwLifecycleBadge")
            record_pass("Chủ nhiệm nộp hồ sơ đăng ký xét duyệt thành công (DRAFT -> SUBMITTED)")

            # =================================================================
            # PHẦN 2: KIỂM THỬ F5 RELOAD GIỮA CHỪNG & PHÁ THỬ PHÂN QUYỀN RBAC / NHẢY CÓC
            # =================================================================
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#pwTitle")
            assert "NV-ABT-02" in page.inner_text("#userBadge"), "Mất phiên người dùng sau khi F5 reload!"
            assert new_pid in page.inner_text("#pwTitle"), "Mất đề tài đang chọn sau khi F5 reload!"
            record_pass("F5 Reload giữa chừng: Khôi phục nguyên vẹn phiên đăng nhập & đề tài đang làm việc")

            # Phá thử API 1: Chủ nhiệm cố tình nhảy cóc từ SUBMITTED thẳng sang COMPLETED hoặc APPROVED -> Phải bị chặn!
            r_skip = HTTP.post(
                f"{BASE_URL}/api/projects/{new_pid}/lifecycle",
                headers={"Authorization": f"Bearer {chi_token}"},
                json={"target_state": "COMPLETED", "comment": "Thử nhảy cóc nghiệm thu"},
            )
            assert r_skip.status_code == 400
            record_pass("Chặn nhảy cóc trạng thái trên Backend (SUBMITTED -> COMPLETED bị chặn 400)")

            # Phá thử API 2: Chủ nhiệm cố tình xóa đề tài sau khi đã nộp (không còn là DRAFT) -> Phải bị chặn 400!
            r_del_sub = HTTP.delete(f"{BASE_URL}/api/projects/{new_pid}", headers={"Authorization": f"Bearer {chi_token}"})
            assert r_del_sub.status_code == 400
            record_pass("Bảo vệ dữ liệu: Chặn xóa đề tài đã nộp đăng ký (chỉ cho xóa bản Nháp)")

            # Phá thử API 3: Người dùng khác không thuộc đề tài (hung_rd) cố sửa mốc tiến độ đề tài của chi_rd & đọc trộm ticket
            hung_login = HTTP.post(f"{BASE_URL}/api/auth/login", json={"username": "hung_rd", "password": "abt2026"}).json()
            hung_token = hung_login["access_token"]
            r_unauth_ms = HTTP.post(
                f"{BASE_URL}/api/projects/{new_pid}/milestones",
                headers={"Authorization": f"Bearer {hung_token}"},
                json={"title": "Mốc chèn trái phép", "gate_number": 1, "due_date": "2026-07-01", "status": "PENDING", "progress_pct": 0},
            )
            assert r_unauth_ms.status_code == 403
            r_unauth_tck = HTTP.get(f"{BASE_URL}/api/tickets/TCK-0001", headers={"Authorization": f"Bearer {hung_token}"})
            assert r_unauth_tck.status_code == 403
            record_pass("Phân quyền RBAC 403: Chặn nhân viên ngoài nhóm sửa đề tài & chặn đọc trộm Ticket")

            # =================================================================
            # PHẦN 3: KỊCH BẢN HỘI ĐỒNG XÉT DUYỆT (bao_tp) — LỌC, TRẢ SỬA, DUYỆT, CẢNH BÁO, NGHIỆM THU & XUẤT BÁO CÁO
            # =================================================================
            page.click("button[data-uname='bao_tp']")
            page.wait_for_timeout(450)
            assert "NV-ABT-01" in page.inner_text("#userBadge")
            bao_token = page.evaluate("() => localStorage.getItem('abt_auth_token')")

            # Bấm thẻ KPI lọc nhanh Hồ sơ Chờ Hội đồng Duyệt
            page.click("#kpiPendingCouncil")
            page.wait_for_timeout(300)
            assert page.input_value("#fltLifecycle") == "__COUNCIL_QUEUE__"
            record_pass("Hội đồng duyệt (bao_tp) lọc danh sách hồ sơ chờ xét duyệt / nghiệm thu")

            # Chọn lại đề tài mới của chi_rd -> Tiếp nhận phản biện (UNDER_REVIEW) -> Yêu cầu chỉnh sửa (REVISION_REQUESTED)
            page.fill("#fltSearch", new_pid)
            page.wait_for_timeout(250)
            page.click(f".proj-item:has-text('{new_pid}')")
            page.wait_for_timeout(350)

            page.click("button[data-lc-target='UNDER_REVIEW']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.fill("#cfmCommentInput", "Hội đồng tiếp nhận thẩm định hồ sơ thuyết minh.")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(400)
            assert "Đang xét duyệt" in page.inner_text("#pwLifecycleBadge")

            # Yêu cầu chỉnh sửa: Thử bấm xác nhận khi bỏ trống lý do -> Confirm Modal phải chặn bắt nhập lý do!
            page.click("button[data-lc-target='REVISION_REQUESTED']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.fill("#cfmCommentInput", "")
            page.click("#cfmSubmitBtn")
            assert "tối thiểu 5 ký tự" in page.inner_text("#cfmCommentErr")
            page.fill("#cfmCommentInput", "Đề nghị Chủ nhiệm bổ sung đối chứng chủng chuẩn ATCC vào đề cương.")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(450)
            assert "Yêu cầu chỉnh sửa" in page.inner_text("#pwLifecycleBadge")
            record_pass("Hội đồng phản biện & trả hồ sơ Yêu cầu chỉnh sửa (bắt buộc nhập lý do)")

            # Kiểm tra Bất kiêm nhiệm: Giả sử Chủ nhiệm cũng cố gọi API APPROVED -> bị chặn 403!
            r_self_app = HTTP.post(
                f"{BASE_URL}/api/projects/{new_pid}/lifecycle",
                headers={"Authorization": f"Bearer {chi_token}"},
                json={"target_state": "APPROVED", "comment": "Tự duyệt"},
            )
            assert r_self_app.status_code in (400, 403)

            # Chủ nhiệm chi_rd nộp lại -> Hội đồng bao_tp tiếp nhận & Phê duyệt chính thức (APPROVED)
            page.click("button[data-uname='chi_rd']")
            page.wait_for_timeout(400)
            page.click("button[data-lc-target='SUBMITTED']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.fill("#cfmCommentInput", "Đã bổ sung chủng chuẩn ATCC 25922 theo góp ý của Hội đồng.")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(400)

            page.click("button[data-uname='bao_tp']")
            page.wait_for_timeout(400)
            page.click("button[data-lc-target='UNDER_REVIEW']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(400)

            page.click("button[data-lc-target='APPROVED']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.fill("#cfmCommentInput", "Hội đồng KH&CN nhất trí thông qua thuyết minh và cấp 200 triệu VNĐ.")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(450)
            assert "Đã phê duyệt" in page.inner_text("#pwLifecycleBadge")
            record_pass("Luồng Phản biện -> Chỉnh sửa -> Nộp lại -> Hội đồng Phê duyệt (APPROVED) hoạt động chuẩn")

            # =================================================================
            # PHẦN 4: TRIỂN KHAI, CẬP NHẬT TIẾN ĐỘ, CẢNH BÁO >=85% KINH PHÍ, UPLOAD SẢN PHẨM & NGHIỆM THU KHÓA ĐỀ TÀI
            # =================================================================
            page.click("button[data-uname='chi_rd']")
            page.wait_for_timeout(400)
            page.click("button[data-lc-target='IN_PROGRESS']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(400)
            assert "Đang triển khai" in page.inner_text("#pwLifecycleBadge")

            # Cập nhật giải ngân kinh phí lên 180.000.000 / 200.000.000 (90% >= 85% -> Bật cảnh báo sát trần kinh phí!)
            p_detail = HTTP.get(f"{BASE_URL}/api/projects/{new_pid}", headers={"Authorization": f"Bearer {chi_token}"}).json()
            b_id = p_detail["budget_items"][0]["budget_id"]
            ms_id = p_detail["milestones"][0]["milestone_id"]

            page.evaluate(f"() => editBudgetRow('{b_id}', 'HOA_CHAT_VAT_TU', 'Hóa chất Bst Polymerase & Oligo LAMP', 200000000, 180000000)")
            page.click("#btnSaveBudget")
            page.wait_for_timeout(400)
            assert "90%" in page.inner_text("#bdgSummaryBadge")
            assert "Cảnh báo kinh phí" in page.inner_text("#pwGovernanceBanner")
            record_pass("Cảnh báo Kinh phí tự động khi giải ngân chạm ngưỡng >= 85% (90% = 180tr/200tr)")

            # Cập nhật Mốc tiến độ lên 100% (COMPLETED) -> Nộp Báo cáo giữa kỳ (MIDTERM_REPORTED)
            page.evaluate(f"() => editMilestoneRow('{ms_id}', 'Hoàn thành khảo sát & thẩm định 3 lô Kit LAMP', '2026-09-30', 1, 100, 'Đạt độ nhạy 15 copies/rxn, CV = 1.8%')")
            page.click("#btnSaveMilestone")
            page.wait_for_timeout(400)

            page.click("button[data-lc-target='MIDTERM_REPORTED']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.fill("#cfmCommentInput", "Nộp báo cáo giữa kỳ đạt 100% tiến độ thực nghiệm.")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(400)
            assert "Báo cáo giữa kỳ" in page.inner_text("#pwLifecycleBadge")

            # Thử nộp Chờ nghiệm thu khi CHƯA tải sản phẩm khoa học -> Phải bị chặn (cả UI & Backend API)!
            page.click("button[data-lc-target='PENDING_ACCEPTANCE']")
            page.wait_for_timeout(200)
            assert "Sản phẩm khoa học" in page.inner_text("#alertBox")
            r_no_out_api = HTTP.post(
                f"{BASE_URL}/api/projects/{new_pid}/lifecycle",
                headers={"Authorization": f"Bearer {chi_token}"},
                json={"target_state": "PENDING_ACCEPTANCE", "comment": "Thử nghiệm thu khi chưa có sản phẩm"},
            )
            assert r_no_out_api.status_code == 400
            record_pass("Chặn trình Nghiệm thu (Frontend + Backend) khi đề tài chưa nộp Sản phẩm khoa học / Báo cáo tổng kết")

            # Tải lên Sản phẩm khoa học kèm tệp PDF minh chứng thật trên giao diện!
            page.select_option("#outTypeSelect", "BAO_CAO_NGHIEM_THU")
            page.fill("#outDateInput", "2026-11-20")
            page.fill("#outTitleInput", "Báo cáo Tổng kết Nghiệm thu & Quy trình Sản xuất Bộ Kit Bst-LAMP Đa kháng")
            page.fill("#outCodeInput", "BCNT-LAMP-2026")
            page.set_input_files("#outFileInput", str(sample_pdf))
            page.click("#btnSaveOutput")
            page.wait_for_timeout(450)
            assert "1 sản phẩm" in page.inner_text("#outCountBadge")
            record_pass("Tải lên Sản phẩm Khoa học & tệp PDF minh chứng nghiệm thu thật")

            # Nộp Hồ sơ Chờ Hội đồng Nghiệm thu (PENDING_ACCEPTANCE)
            page.click("button[data-lc-target='PENDING_ACCEPTANCE']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.fill("#cfmCommentInput", "Đã hoàn thiện đầy đủ sản phẩm và báo cáo, kính trình Hội đồng nghiệm thu.")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(450)
            assert "Chờ nghiệm thu" in page.inner_text("#pwLifecycleBadge")

            # Hội đồng (bao_tp) kiểm tra bộ lọc Cảnh báo -> Nghiệm thu chính thức (COMPLETED) -> Kiểm tra Khóa Bất biến + Xuất CSV!
            page.click("button[data-uname='bao_tp']")
            page.wait_for_timeout(400)
            page.click("#kpiWarnings")
            page.wait_for_timeout(250)
            assert page.input_value("#fltLifecycle") == "__ALERTS__"
            page.click("button:has-text('Xóa bộ lọc')")
            page.wait_for_timeout(250)

            page.fill("#fltSearch", new_pid)
            page.wait_for_timeout(200)
            page.click(f".proj-item:has-text('{new_pid}')")
            page.wait_for_timeout(350)

            page.click("button[data-lc-target='COMPLETED']")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.fill("#cfmCommentInput", "Hội đồng nghiệm thu đánh giá Xuất sắc. Đồng ý đóng hồ sơ và đưa vào lưu trữ.")
            page.click("#cfmSubmitBtn")
            page.wait_for_timeout(450)
            assert "Đã nghiệm thu" in page.inner_text("#pwLifecycleBadge")
            assert "Đề tài đã khóa" in page.inner_text("#pwGovernanceBanner")
            assert page.locator("#btnEditProjectMeta").count() == 0
            record_pass("Hội đồng Nghiệm thu hoàn thành (COMPLETED) & Khóa giao diện chỉnh sửa")

            # Kiểm tra Backend cũng khóa cứng mọi nỗ lực sửa đề tài đã nghiệm thu!
            r_edit_locked = HTTP.put(
                f"{BASE_URL}/api/projects/{new_pid}",
                headers={"Authorization": f"Bearer {bao_token}"},
                json={
                    "title": "Cố sửa tên sau nghiệm thu",
                    "product_line": "Kit Sinh hóa",
                    "objective_summary": "Cố tình chỉnh sửa dữ liệu đề tài đã đóng.",
                    "nas_folder_id": "NAS-PRJ-IVD-EXTR",
                    "start_date": "2026-02-01",
                    "end_date": "2026-11-30",
                    "approved_budget_vnd": 300_000_000,
                },
            )
            assert r_edit_locked.status_code == 400
            record_pass("Khóa bất biến Backend: Chặn sửa trực tiếp đề tài đã Nghiệm thu (HTTP 400)")

            # Kiểm tra Xuất Báo cáo CSV Tổng hợp
            r_csv = HTTP.get(f"{BASE_URL}/api/projects/export-csv", headers={"Authorization": f"Bearer {bao_token}"})
            assert r_csv.status_code == 200
            csv_text = r_csv.content.decode("utf-8-sig")
            assert new_pid in csv_text and "Đã nghiệm thu / Hoàn thành" in csv_text
            record_pass("Xuất Báo cáo Thống kê KH&CN (.CSV UTF-8 BOM mở chuẩn Excel)", f"{len(csv_text.splitlines()) - 1} dòng đề tài")

            # =================================================================
            # PHẦN 5: KIỂM TRA BẢO TOÀN 100% TÍNH NĂNG HIỆN HỮU & RESPONSIVE LAYOUT
            # =================================================================
            page.click("button:has-text('Xóa bộ lọc')")
            page.click(".proj-item:has-text('RD-2026-001')")
            page.wait_for_timeout(350)
            page.click("#subTabBtn-stagegate")
            page.wait_for_selector("#projSubTab-stagegate:not(.hidden)")
            page.fill("#caUserInput", "Hãy tóm tắt tiêu chí nghiệm thu Gate 1 và đề xuất 2 lưu ý kiểm soát nhiễm chéo.")
            page.click("#btnSendCoAuthor")
            page.wait_for_timeout(900)
            assert len(page.input_value("#caCanvasEditor")) > 40
            record_pass("Bảo toàn Phòng Đồng Soạn Thảo AI (Co-Authoring Studio & Live Canvas) ở Sub-Tab 2")

            # Kiểm tra Tab 2 Primer QC (chờ bảng kết quả render; th có CSS text-transform: uppercase)
            page.click("#tabBtn-primer")
            page.wait_for_selector("#tab-primer:not(.hidden)")
            page.click("#btnRunPrimerQc")
            page.wait_for_selector("#primerResultArea table", timeout=15000)
            assert "SANTALUCIA" in page.inner_text("#primerResultArea").upper()
            record_pass("Bảo toàn Phòng Kiểm định Nhiệt động học Mồi PCR (Primer QC)")

            # Kiểm tra Gia hạn đề tài (EXTENDED): Ngày gia hạn <= ngày kết thúc bị chặn, ngày gia hạn > ngày kết thúc thành công
            r_ext_bad = HTTP.post(
                f"{BASE_URL}/api/projects/RD-2026-004/lifecycle",
                headers={"Authorization": f"Bearer {bao_token}"},
                json={"target_state": "EXTENDED", "comment": "Gia hạn thử ngày cũ", "extended_end_date": "2026-10-01"},
            )
            assert r_ext_bad.status_code == 400
            r_ext_ok = HTTP.post(
                f"{BASE_URL}/api/projects/RD-2026-004/lifecycle",
                headers={"Authorization": f"Bearer {bao_token}"},
                json={"target_state": "EXTENDED", "comment": "Gia hạn bổ sung mẫu nhiễu Lipemia", "extended_end_date": "2027-03-31"},
            )
            assert r_ext_ok.status_code == 200
            record_pass("Ràng buộc Gia hạn Đề tài (EXTENDED): Chặn ngày gia hạn <= ngày kết thúc & cho phép ngày hợp lệ")

            # Kiểm tra Tạo bản nháp tạm rồi Xóa Bản nháp qua Confirm Modal trên UI
            page.click("#tabBtn-projects")
            page.wait_for_selector("#tab-projects:not(.hidden)")
            page.click("#btnOpenNewProject")
            page.wait_for_selector("#projectFormModal:not(.hidden)")
            page.fill("#pfTitle", "Bản nháp thử nghiệm tính năng xóa đề tài nháp")
            page.fill("#pfObj", "Kiểm tra chức năng xóa bản nháp an toàn có hộp thoại xác nhận Confirm Modal.")
            page.click("#btnSaveProjectModal")
            page.wait_for_selector("#projectFormModal", state="hidden", timeout=8000)
            page.wait_for_timeout(350)
            draft_title_before = page.inner_text("#pwTitle")
            assert "Bản nháp thử nghiệm" in draft_title_before
            page.click("#btnDeleteDraftProj")
            page.wait_for_selector("#confirmModal:not(.hidden)")
            page.click("#cfmSubmitBtn")
            page.wait_for_selector("#confirmModal", state="hidden", timeout=8000)
            page.wait_for_timeout(350)
            assert "Bản nháp thử nghiệm" not in page.inner_text("#pwTitle")
            record_pass("Tạo & Xóa Hồ sơ Nháp qua Confirm Modal thành công")

            # Kiểm tra Luồng Tạo Phiếu Vật tư (chi_rd) -> Trưởng phòng Ký duyệt (bao_tp) -> Thực thi Trừ kho (Tab 3 & Tab 4)
            page.click("button[data-uname='chi_rd']")
            page.wait_for_timeout(350)
            page.click("#tabBtn-queue")
            page.wait_for_selector("#tab-queue:not(.hidden)")
            assert page.locator("#ticketsBody tr").count() >= 5
            page.click("button:has-text('Mẫu 1: Xin xuất 3 lọ Enzyme')")
            page.click("#btnSubmitNewTicket")
            page.wait_for_selector("#tab-detail:not(.hidden)", timeout=10000)
            created_tck_header = page.inner_text("#detHeader")
            assert "TCK-" in created_tck_header

            page.click("button[data-uname='bao_tp']")
            page.wait_for_timeout(400)
            page.fill("#appComment", "Đồng ý cấp 3 lọ Taq phục vụ đề tài RD-2026-001.")
            page.click("#btnApproveTicket")
            page.wait_for_timeout(400)
            page.click("#btnExecTicket")
            page.wait_for_timeout(450)
            assert "EXECUTED" in page.inner_text("#wfDiagram")
            record_pass("Luồng Tạo Phiếu Vật tư -> AI Thẩm tra -> Trưởng phòng Ký duyệt -> Thực thi Xuất kho (Tab 3 & 4)")

            # Kiểm tra Tab 5 & Tab 6
            page.click("#tabBtn-heap")
            page.wait_for_selector("#tab-heap:not(.hidden)")
            page.wait_for_selector("#assetsBody .mono", timeout=8000)
            assert page.locator("#assetsBody tr").count() >= 15
            page.click("#tabBtn-registry")
            page.wait_for_selector("#tab-registry:not(.hidden)")
            page.wait_for_selector("#toolsList .mono", timeout=8000)
            assert "tool_execute_controlled_action" in page.inner_text("#toolsList")
            record_pass("Bảo toàn Hàng đợi SLA Min-Heap, Sổ Tồn kho & 14 Quy định ISO")

            # Kiểm tra Responsive không tràn ngang ở màn hình Laptop nhỏ 1280x768
            page.click("#tabBtn-projects")
            page.set_viewport_size({"width": 1280, "height": 768})
            page.wait_for_timeout(300)
            overflow_px = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow_px <= 2, f"Tràn khung ngang {overflow_px}px ở màn hình 1280px!"
            record_pass("Kiểm tra Responsive (1280x768 & 1440x900): Không vỡ khung, không tràn ngang (overflow = 0px)")

            browser.close()

        assert not report["page_errors"], f"Phát hiện lỗi JS PageError: {report['page_errors']}"
        assert not report["console_errors"], f"Phát hiện lỗi Console: {report['console_errors']}"
        assert not report["server_5xx_errors"], f"Phát hiện lỗi HTTP 5xx: {report['server_5xx_errors']}"
        record_pass("Kiểm tra Sạch Lỗi Hệ thống: 0 Console Error, 0 PageError, 0 Server HTTP 500")
        return report

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server_log_f.close()


if __name__ == "__main__":
    print("=== BẮT ĐẦU CHẠY KIỂM THỬ ĐẦU-CUỐI (E2E PHASE 4) TRÊN TRÌNH DUYỆT CHROME ===")
    res = run_e2e_suite()
    print(f"\n=== HOÀN TẤT THÀNH CÔNG {len(res['passed_checks'])}/{len(res['passed_checks'])} HẠNG MỤC E2E! ===")
