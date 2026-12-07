# -*- coding: utf-8 -*-
"""
Mô-đun Nghiệp vụ Quản lý Khoa học & Công nghệ (R&D / Academic Research Governance Engine):
1. Máy trạng thái (State Machine) vòng đời đề tài NCKH (12 trạng thái chuẩn, chống nhảy cóc).
2. Phân quyền chặt theo vai trò (RBAC: Hội đồng xét duyệt, Phòng QLKH, Chủ nhiệm đề tài, Thành viên)
   kết hợp Nguyên tắc Bất kiêm nhiệm (Chủ nhiệm không được tự phê duyệt / tự nghiệm thu đề tài của mình)
   và Khóa bất biến (Immutability Lock) khi đề tài đã nghiệm thu hoặc đang trên bàn xét duyệt.
3. Ràng buộc toán học & thời gian:
   - start_date <= milestone.due_date <= end_date (hoặc extended_end_date)
   - Tổng tỷ lệ đóng góp nhân sự = 100% khi nộp duyệt (không bao giờ vượt 100%)
   - Tổng dự toán thành phần khớp 100% dự toán đề tài khi nộp duyệt; chặn chi tiêu vượt trần dự toán;
     cảnh báo sớm khi giải ngân >= 85% hoặc mốc tiến độ quá hạn.
"""
import csv
import datetime as dt
import io
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple

from app.db import next_numeric_id, now_iso


LIFECYCLE_LABELS_VI: Dict[str, str] = {
    "DRAFT": "Nháp",
    "SUBMITTED": "Đã nộp đăng ký",
    "UNDER_REVIEW": "Đang xét duyệt / Phản biện",
    "REVISION_REQUESTED": "Yêu cầu chỉnh sửa",
    "APPROVED": "Đã phê duyệt",
    "IN_PROGRESS": "Đang triển khai",
    "MIDTERM_REPORTED": "Báo cáo giữa kỳ",
    "PENDING_ACCEPTANCE": "Chờ nghiệm thu",
    "COMPLETED": "Đã nghiệm thu / Hoàn thành",
    "EXTENDED": "Gia hạn",
    "SUSPENDED": "Đình chỉ",
    "CANCELLED": "Hủy",
}

PROJECT_LEVEL_LABELS_VI: Dict[str, str] = {
    "CAP_CONG_TY": "Đề tài Trọng điểm Cấp Công ty",
    "CAP_BO_SO": "Đề tài KH&CN Cấp Sở / Bộ",
    "CAI_TIEN_ECR": "Đề tài Cải tiến Kỹ thuật (ECR)",
}

MEMBER_ROLE_LABELS_VI: Dict[str, str] = {
    "CHU_NHIEM": "Chủ nhiệm đề tài",
    "THU_KY_KH": "Thư ký khoa học",
    "THANH_VIEN_CHINH": "Thành viên nghiên cứu chính",
    "KY_THUAT_VIEN": "Kỹ thuật viên thực nghiệm",
}

BUDGET_CATEGORY_LABELS_VI: Dict[str, str] = {
    "HOA_CHAT_VAT_TU": "Hóa chất, Enzyme & Vật tư tiêu hao Lab",
    "THUE_THIET_BI_KIEM_DINH": "Khấu hao Thiết bị & Kiểm định Độc lập",
    "CONG_LAO_DONG_KH": "Công lao động khoa học & Thực nghiệm",
    "CONG_BO_SHTT_KHAC": "Công bố khoa học, SHTT & Chi phí khác",
}

OUTPUT_TYPE_LABELS_VI: Dict[str, str] = {
    "BAI_BAO_KHOA_HOC": "Bài báo / Công bố khoa học",
    "SANG_CHE_GPHI": "Sáng chế / Giải pháp hữu ích",
    "QUY_TRINH_SOP": "Quy trình Công nghệ / Bộ SOP chuẩn ISO",
    "SAN_PHAM_KIT_MAU": "Sản phẩm Bộ Kit mẫu / Chế phẩm IVD",
    "BAO_CAO_NGHIEM_THU": "Báo cáo Tổng kết / Hồ sơ Nghiệm thu",
}

# Ma trận chuyển trạng thái hợp lệ (tuyệt đối không cho phép nhảy cóc)
ALLOWED_LIFECYCLE_TRANSITIONS: Dict[str, Set[str]] = {
    "DRAFT": {"SUBMITTED", "CANCELLED"},
    "SUBMITTED": {"UNDER_REVIEW", "REVISION_REQUESTED", "CANCELLED"},
    "UNDER_REVIEW": {"APPROVED", "REVISION_REQUESTED", "CANCELLED"},
    "REVISION_REQUESTED": {"SUBMITTED", "CANCELLED"},
    "APPROVED": {"IN_PROGRESS", "SUSPENDED", "CANCELLED"},
    "IN_PROGRESS": {"MIDTERM_REPORTED", "EXTENDED", "SUSPENDED", "CANCELLED"},
    "MIDTERM_REPORTED": {"PENDING_ACCEPTANCE", "IN_PROGRESS", "EXTENDED", "SUSPENDED"},
    "EXTENDED": {"MIDTERM_REPORTED", "PENDING_ACCEPTANCE", "SUSPENDED", "CANCELLED"},
    "SUSPENDED": {"IN_PROGRESS", "CANCELLED"},
    "PENDING_ACCEPTANCE": {"COMPLETED", "REVISION_REQUESTED"},
    "COMPLETED": set(),   # Khóa bất biến sau nghiệm thu
    "CANCELLED": set(),   # Khóa bất biến sau khi hủy
}

LOCKED_LIFECYCLE_STATES: Set[str] = {"COMPLETED", "CANCELLED", "SUSPENDED"}
REVIEW_FROZEN_METADATA_STATES: Set[str] = {"SUBMITTED", "UNDER_REVIEW", "PENDING_ACCEPTANCE"}


def get_effective_end_date(project_row: Dict[str, Any]) -> str:
    ext = (project_row.get("extended_end_date") or "").strip()
    return ext if ext else (project_row.get("end_date") or "2026-12-31").strip()


def get_user_project_relation(
    conn: sqlite3.Connection,
    project_row: Dict[str, Any],
    user: Dict[str, Any],
) -> Dict[str, bool]:
    uid = user["user_id"]
    sys_role = user["role"]
    is_pi = (project_row["lead_user_id"] == uid)
    mem_row = conn.execute(
        "SELECT 1 FROM rd_project_members WHERE project_id = ? AND user_id = ?",
        (project_row["project_id"], uid),
    ).fetchone()
    is_member = bool(mem_row) or is_pi
    is_council_approver = sys_role in ("APPROVER", "ADMIN")
    is_qlkh_support = sys_role in ("SUPPORT", "ADMIN")
    return {
        "is_pi": is_pi,
        "is_member": is_member,
        "is_council_approver": is_council_approver,
        "is_qlkh_support": is_qlkh_support,
        "is_admin": sys_role == "ADMIN",
    }


def assert_project_not_locked(project_row: Dict[str, Any], action_desc: str = "chỉnh sửa"):
    st = project_row.get("lifecycle_state") or "IN_PROGRESS"
    if st in LOCKED_LIFECYCLE_STATES:
        label = LIFECYCLE_LABELS_VI.get(st, st)
        raise ValueError(
            f"Đề tài {project_row['project_id']} đang ở trạng thái khóa '{label}' ({st}) — không được phép {action_desc} trực tiếp!"
        )


def assert_can_manage_structure(
    conn: sqlite3.Connection,
    project_row: Dict[str, Any],
    user: Dict[str, Any],
    action_desc: str = "cập nhật cấu trúc đề tài",
):
    """Kiểm tra quyền sửa thông tin gốc, nhân sự và phân bổ dự toán (Chỉ Chủ nhiệm đề tài hoặc Phòng QLKH/Quản trị)."""
    assert_project_not_locked(project_row, action_desc)
    st = project_row.get("lifecycle_state") or "IN_PROGRESS"
    if st in REVIEW_FROZEN_METADATA_STATES:
        label = LIFECYCLE_LABELS_VI.get(st, st)
        raise ValueError(
            f"Hồ sơ đề tài đang ở trạng thái '{label}' ({st}) trên bàn Hội đồng — đã tạm khóa chỉnh sửa cấu trúc & dự toán. "
            "Nếu cần điều chỉnh, Hội đồng phải chuyển trạng thái về 'Yêu cầu chỉnh sửa' (REVISION_REQUESTED)."
        )
    rel = get_user_project_relation(conn, project_row, user)
    if not (rel["is_pi"] or rel["is_qlkh_support"] or rel["is_council_approver"]):
        raise PermissionError(
            f"CHẶN PHÂN QUYỀN (RBAC): Chỉ Chủ nhiệm đề tài ({project_row['lead_user_id']}) hoặc Cán bộ Quản lý KH&CN mới có quyền {action_desc}!"
        )


def assert_can_contribute_execution(
    conn: sqlite3.Connection,
    project_row: Dict[str, Any],
    user: Dict[str, Any],
    action_desc: str = "cập nhật tiến độ / sản phẩm khoa học",
):
    """Kiểm tra quyền cập nhật tiến độ mốc, giải ngân thực tế, nhật ký thực nghiệm & sản phẩm khoa học."""
    assert_project_not_locked(project_row, action_desc)
    rel = get_user_project_relation(conn, project_row, user)
    if not (rel["is_member"] or rel["is_qlkh_support"] or rel["is_council_approver"]):
        raise PermissionError(
            f"CHẶN PHÂN QUYỀN (RBAC): Tài khoản {user['user_id']} không thuộc danh sách nhân sự tham gia đề tài {project_row['project_id']}, không được phép {action_desc}!"
        )


def compute_project_governance_metrics(
    conn: sqlite3.Connection,
    project_row: Dict[str, Any],
    today_iso: Optional[str] = None,
) -> Dict[str, Any]:
    """Tính toán toàn bộ chỉ số liên kết 4 chiều, cảnh báo trễ hạn & cảnh báo kinh phí cho 1 đề tài."""
    pid = project_row["project_id"]
    today_d = dt.date.fromisoformat(today_iso) if today_iso else dt.date.today()

    members = [
        dict(r)
        for r in conn.execute(
            """SELECT m.*, u.full_name, u.department, u.specialty, u.role AS system_role
               FROM rd_project_members m
               LEFT JOIN users u ON m.user_id = u.user_id
               WHERE m.project_id = ?
               ORDER BY CASE m.member_role WHEN 'CHU_NHIEM' THEN 0 WHEN 'THU_KY_KH' THEN 1 ELSE 2 END, m.joined_at ASC""",
            (pid,),
        ).fetchall()
    ]
    for m in members:
        m["member_role_label"] = MEMBER_ROLE_LABELS_VI.get(m["member_role"], m["member_role"])

    milestones = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM rd_project_milestones WHERE project_id = ? ORDER BY due_date ASC, gate_number ASC",
            (pid,),
        ).fetchall()
    ]
    overdue_count = 0
    completed_ms_count = 0
    for ms in milestones:
        try:
            due_d = dt.date.fromisoformat(ms["due_date"])
        except ValueError:
            due_d = today_d
        is_overdue = (ms["status"] != "COMPLETED") and (due_d < today_d) and (
            project_row.get("lifecycle_state") not in ("COMPLETED", "CANCELLED")
        )
        ms["is_overdue"] = is_overdue
        if is_overdue:
            overdue_count += 1
        if ms["status"] == "COMPLETED":
            completed_ms_count += 1

    budget_items = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM rd_budget_items WHERE project_id = ? ORDER BY budget_id ASC",
            (pid,),
        ).fetchall()
    ]
    for b in budget_items:
        b["category_label"] = BUDGET_CATEGORY_LABELS_VI.get(b["category"], b["category"])
        b["item_over_allocated"] = float(b["spent_vnd"]) > float(b["allocated_vnd"]) + 0.01

    outputs = [
        dict(r)
        for r in conn.execute(
            """SELECT o.*, u.full_name AS author_name
               FROM rd_scientific_outputs o
               LEFT JOIN users u ON o.author_id = u.user_id
               WHERE o.project_id = ?
               ORDER BY o.published_date DESC, o.created_at DESC""",
            (pid,),
        ).fetchall()
    ]
    for o in outputs:
        o["output_type_label"] = OUTPUT_TYPE_LABELS_VI.get(o["output_type"], o["output_type"])

    history = [
        dict(r)
        for r in conn.execute(
            """SELECT h.*, u.full_name AS actor_name, u.role AS actor_role
               FROM rd_lifecycle_history h
               LEFT JOIN users u ON h.actor_id = u.user_id
               WHERE h.project_id = ?
               ORDER BY h.created_at DESC, h.history_id DESC""",
            (pid,),
        ).fetchall()
    ]
    for h in history:
        h["from_state_label"] = LIFECYCLE_LABELS_VI.get(h["from_state"], h["from_state"])
        h["to_state_label"] = LIFECYCLE_LABELS_VI.get(h["to_state"], h["to_state"])

    total_contrib = round(sum(float(m["contribution_pct"]) for m in members), 2)
    approved_budget = float(project_row.get("approved_budget_vnd") or 0.0)
    total_allocated = round(sum(float(b["allocated_vnd"]) for b in budget_items), 2)
    total_spent = round(sum(float(b["spent_vnd"]) for b in budget_items), 2)
    disbursement_pct = round((total_spent / approved_budget * 100.0), 1) if approved_budget > 0 else 0.0
    allocation_pct = round((total_allocated / approved_budget * 100.0), 1) if approved_budget > 0 else 100.0

    avg_progress_pct = (
        round(sum(int(ms["progress_pct"]) for ms in milestones) / len(milestones), 1)
        if milestones
        else 0.0
    )

    eff_end = get_effective_end_date(project_row)
    try:
        proj_overdue = (
            project_row.get("lifecycle_state") not in ("COMPLETED", "CANCELLED")
            and dt.date.fromisoformat(eff_end) < today_d
        )
    except ValueError:
        proj_overdue = False

    alerts: List[str] = []
    if overdue_count > 0:
        alerts.append(f"Trễ hạn {overdue_count} mốc tiến độ")
    if proj_overdue:
        alerts.append(f"Quá hạn kết thúc đề tài ({eff_end})")
    if approved_budget > 0 and disbursement_pct >= 85.0:
        alerts.append(f"Cảnh báo kinh phí: Đã giải ngân {disbursement_pct}% dự toán")
    if abs(total_contrib - 100.0) > 0.01:
        alerts.append(f"Tỷ lệ đóng góp nhân sự hiện đạt {total_contrib}% (chưa khớp 100%)")

    return {
        "members": members,
        "milestones": milestones,
        "budget_items": budget_items,
        "scientific_outputs": outputs,
        "lifecycle_history": history,
        "governance_summary": {
            "total_members": len(members),
            "total_contribution_pct": total_contrib,
            "contribution_is_100": abs(total_contrib - 100.0) <= 0.01,
            "approved_budget_vnd": approved_budget,
            "total_allocated_vnd": total_allocated,
            "total_spent_vnd": total_spent,
            "remaining_budget_vnd": round(approved_budget - total_spent, 2),
            "allocation_pct": allocation_pct,
            "allocation_is_100": (approved_budget == 0.0) or (abs(total_allocated - approved_budget) <= 1.0),
            "disbursement_pct": disbursement_pct,
            "budget_near_ceiling": approved_budget > 0 and disbursement_pct >= 85.0,
            "budget_exceeded": approved_budget > 0 and total_spent > approved_budget + 0.01,
            "milestones_total": len(milestones),
            "milestones_completed": completed_ms_count,
            "overdue_milestones_count": overdue_count,
            "project_is_overdue": proj_overdue,
            "avg_progress_pct": avg_progress_pct,
            "scientific_outputs_count": len(outputs),
            "effective_end_date": eff_end,
            "alerts": alerts,
        },
    }


def get_allowed_actions_for_user(
    conn: sqlite3.Connection,
    project_row: Dict[str, Any],
    user: Dict[str, Any],
) -> List[Dict[str, str]]:
    """Trả về danh sách các nút chuyển trạng thái hợp lệ cho đúng vai trò người đang đăng nhập."""
    cur_st = project_row.get("lifecycle_state") or "IN_PROGRESS"
    candidates = ALLOWED_LIFECYCLE_TRANSITIONS.get(cur_st, set())
    rel = get_user_project_relation(conn, project_row, user)

    actions: List[Dict[str, str]] = []
    ordered_targets = [
        "SUBMITTED",
        "UNDER_REVIEW",
        "APPROVED",
        "REVISION_REQUESTED",
        "IN_PROGRESS",
        "MIDTERM_REPORTED",
        "PENDING_ACCEPTANCE",
        "COMPLETED",
        "EXTENDED",
        "SUSPENDED",
        "CANCELLED",
    ]
    for tgt in ordered_targets:
        if tgt not in candidates:
            continue
        ok, _ = check_transition_permission(cur_st, tgt, project_row, user, rel)
        if ok:
            actions.append({
                "target_state": tgt,
                "label_vi": _transition_action_button_label(cur_st, tgt),
                "target_state_label": LIFECYCLE_LABELS_VI.get(tgt, tgt),
            })
    return actions


def _transition_action_button_label(cur_st: str, tgt: str) -> str:
    mapping = {
        "SUBMITTED": "📨 Nộp Hồ sơ Đăng ký Xét duyệt",
        "UNDER_REVIEW": "🔍 Tiếp nhận & Đưa vào Hội đồng Phản biện",
        "APPROVED": "✅ Hội đồng Phê duyệt Đề tài",
        "REVISION_REQUESTED": "↩️ Yêu cầu Chủ nhiệm Chỉnh sửa / Bổ sung",
        "IN_PROGRESS": "🚀 Khởi động / Tiếp tục Triển khai Đề tài",
        "MIDTERM_REPORTED": "📊 Nộp Báo cáo Giữa kỳ",
        "PENDING_ACCEPTANCE": "🎓 Nộp Hồ sơ Chờ Hội đồng Nghiệm thu",
        "COMPLETED": "🏆 Hội đồng Nghiệm thu & Đóng Đề tài",
        "EXTENDED": "⏳ Phê duyệt Gia hạn Thời gian",
        "SUSPENDED": "⏸ Đình chỉ Tạm thời Đề tài",
        "CANCELLED": "⛔ Hủy Đề tài",
    }
    return mapping.get(tgt, LIFECYCLE_LABELS_VI.get(tgt, tgt))


def check_transition_permission(
    cur_st: str,
    tgt_st: str,
    project_row: Dict[str, Any],
    user: Dict[str, Any],
    rel: Dict[str, bool],
) -> Tuple[bool, str]:
    """Kiểm tra phân quyền RBAC và Nguyên tắc Bất kiêm nhiệm trên từng cạnh chuyển trạng thái."""
    is_pi = rel["is_pi"]
    is_council = rel["is_council_approver"]
    is_qlkh = rel["is_qlkh_support"]
    is_admin = rel["is_admin"]

    if tgt_st == "SUBMITTED":
        if not (is_pi or is_admin):
            return False, "Chỉ Chủ nhiệm đề tài mới có quyền nộp hồ sơ đăng ký xét duyệt."
        return True, ""

    if tgt_st == "UNDER_REVIEW":
        if not (is_qlkh or is_council):
            return False, "Chỉ Phòng Quản lý KH&CN hoặc Hội đồng xét duyệt mới có quyền tiếp nhận hồ sơ phản biện."
        if is_pi and not is_admin:
            return False, "Nguyên tắc Bất kiêm nhiệm: Chủ nhiệm đề tài không được tự tiếp nhận thẩm định hồ sơ của chính mình."
        return True, ""

    if tgt_st == "REVISION_REQUESTED":
        if not (is_council or is_qlkh):
            return False, "Chỉ Hội đồng xét duyệt hoặc Phòng QLKH mới có quyền trả hồ sơ yêu cầu chỉnh sửa."
        if is_pi and not is_admin:
            return False, "Nguyên tắc Bất kiêm nhiệm: Chủ nhiệm đề tài không tự trả hồ sơ phản biện của chính mình."
        return True, ""

    if tgt_st == "APPROVED":
        if not is_council:
            return False, "Chỉ Hội đồng xét duyệt / Trưởng phòng R&D (vai trò APPROVER) mới có thẩm quyền phê duyệt đề tài!"
        if is_pi:
            return False, "VI PHẠM BẤT KIÊM NHIỆM: Chủ nhiệm đề tài tuyệt đối không được tự phê duyệt đề tài của chính mình!"
        return True, ""

    if tgt_st == "IN_PROGRESS":
        if cur_st == "SUSPENDED":
            if not is_council:
                return False, "Đề tài đang bị đình chỉ — chỉ Hội đồng xét duyệt / Trưởng phòng R&D mới có quyền khôi phục triển khai."
            if is_pi:
                return False, "Chủ nhiệm đề tài không được tự mở khóa đề tài đang bị đình chỉ của mình."
            return True, ""
        if not (is_pi or is_qlkh or is_council):
            return False, "Chỉ Chủ nhiệm đề tài hoặc Cán bộ Quản lý KH&CN mới có quyền kích hoạt triển khai đề tài."
        return True, ""

    if tgt_st == "MIDTERM_REPORTED":
        if not (is_pi or rel["is_member"] or is_qlkh):
            return False, "Chỉ Chủ nhiệm hoặc Thành viên đề tài mới có quyền nộp Báo cáo giữa kỳ."
        return True, ""

    if tgt_st == "PENDING_ACCEPTANCE":
        if not (is_pi or is_admin):
            return False, "Chỉ Chủ nhiệm đề tài mới có quyền ký nộp Hồ sơ chờ nghiệm thu cấp Hội đồng."
        return True, ""

    if tgt_st == "COMPLETED":
        if not is_council:
            return False, "Chỉ Hội đồng nghiệm thu / Trưởng phòng R&D (APPROVER) mới có thẩm quyền nghiệm thu hoàn thành đề tài!"
        if is_pi:
            return False, "VI PHẠM BẤT KIÊM NHIỆM: Chủ nhiệm đề tài tuyệt đối không được tự nghiệm thu đề tài của chính mình!"
        return True, ""

    if tgt_st in ("EXTENDED", "SUSPENDED"):
        if not is_council:
            return False, f"Chỉ Hội đồng xét duyệt / Trưởng phòng R&D (APPROVER) mới có quyền quyết định '{LIFECYCLE_LABELS_VI.get(tgt_st)}'."
        if is_pi:
            return False, "Nguyên tắc Bất kiêm nhiệm: Chủ nhiệm đề tài không được tự phê duyệt gia hạn/đình chỉ cho chính mình."
        return True, ""

    if tgt_st == "CANCELLED":
        if cur_st in ("DRAFT", "REVISION_REQUESTED") and is_pi:
            return True, ""
        if is_council and not is_pi:
            return True, ""
        return False, "Chỉ Chủ nhiệm (khi hồ sơ đang ở bản Nháp/Chỉnh sửa) hoặc Hội đồng xét duyệt mới được hủy đề tài."

    return False, "Thao tác không được phân quyền."


def execute_lifecycle_transition(
    conn: sqlite3.Connection,
    project_row: Dict[str, Any],
    actor: Dict[str, Any],
    target_state: str,
    comment: str = "",
    extended_end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Thực thi chuyển trạng thái máy trạng thái NCKH kèm đầy đủ kiểm tra bất biến nghiệp vụ."""
    pid = project_row["project_id"]
    cur_st = project_row.get("lifecycle_state") or "IN_PROGRESS"
    comment_clean = (comment or "").strip()

    allowed_next = ALLOWED_LIFECYCLE_TRANSITIONS.get(cur_st, set())
    if target_state not in allowed_next:
        cur_lbl = LIFECYCLE_LABELS_VI.get(cur_st, cur_st)
        tgt_lbl = LIFECYCLE_LABELS_VI.get(target_state, target_state)
        raise ValueError(
            f"CHẶN NHẢY CÓC TRẠNG THÁI: Không thể chuyển trực tiếp từ '{cur_lbl}' ({cur_st}) sang '{tgt_lbl}' ({target_state})!"
        )

    rel = get_user_project_relation(conn, project_row, actor)
    ok_perm, reason = check_transition_permission(cur_st, target_state, project_row, actor, rel)
    if not ok_perm:
        raise PermissionError(f"CHẶN PHÂN QUYỀN (RBAC): {reason}")

    # Kiểm tra nhận xét bắt buộc đối với các quyết định nhạy cảm của Hội đồng
    if target_state in ("REVISION_REQUESTED", "SUSPENDED", "CANCELLED") and len(comment_clean) < 5:
        raise ValueError(
            f"Vui lòng nhập rõ lý do / yêu cầu cụ thể (tối thiểu 5 ký tự) khi thực hiện '{LIFECYCLE_LABELS_VI[target_state]}'."
        )

    metrics = compute_project_governance_metrics(conn, project_row)
    gov = metrics["governance_summary"]

    # Ràng buộc khi Nộp đăng ký (DRAFT / REVISION_REQUESTED -> SUBMITTED)
    if target_state == "SUBMITTED":
        if not gov["contribution_is_100"]:
            raise ValueError(
                f"Chưa đủ điều kiện nộp đăng ký: Tổng tỷ lệ đóng góp của nhân sự đề tài phải đạt chính xác 100% "
                f"(hiện tại đang là {gov['total_contribution_pct']}%)."
            )
        if not gov["allocation_is_100"]:
            raise ValueError(
                f"Chưa đủ điều kiện nộp đăng ký: Tổng kinh phí phân bổ các hạng mục ({gov['total_allocated_vnd']:,.0f} VNĐ) "
                f"phải khớp 100% với Tổng dự toán đề xuất ({gov['approved_budget_vnd']:,.0f} VNĐ)!"
            )
        if gov["milestones_total"] == 0:
            raise ValueError("Chưa đủ điều kiện nộp đăng ký: Đề tài phải khai báo ít nhất 01 Mốc tiến độ (Milestone) hợp lệ.")

    # Ràng buộc khi Gia hạn (EXTENDED)
    new_ext_date = project_row.get("extended_end_date")
    if target_state == "EXTENDED":
        if not extended_end_date:
            raise ValueError("Khi phê duyệt Gia hạn đề tài, bắt buộc phải chọn Ngày gia hạn mới (extended_end_date).")
        cur_end = dt.date.fromisoformat(get_effective_end_date(project_row))
        ext_d = dt.date.fromisoformat(extended_end_date)
        if ext_d <= cur_end:
            raise ValueError(
                f"Ràng buộc thời gian không hợp lệ: Ngày gia hạn ({extended_end_date}) phải lớn hơn Ngày kết thúc hiện tại ({cur_end.isoformat()})."
            )
        new_ext_date = extended_end_date

    # Ràng buộc khi Báo cáo giữa kỳ (MIDTERM_REPORTED)
    if target_state == "MIDTERM_REPORTED":
        has_progressed = any(int(ms["progress_pct"]) >= 50 or ms["status"] == "COMPLETED" for ms in metrics["milestones"])
        if not has_progressed:
            raise ValueError(
                "Chưa đủ điều kiện nộp Báo cáo giữa kỳ: Cần có ít nhất 01 mốc tiến độ đạt >= 50% hoặc đã Hoàn thành."
            )

    # Ràng buộc khi Chờ nghiệm thu (PENDING_ACCEPTANCE)
    if target_state == "PENDING_ACCEPTANCE":
        if gov["scientific_outputs_count"] == 0:
            raise ValueError(
                "Chưa đủ điều kiện trình Nghiệm thu: Đề tài bắt buộc phải cập nhật ít nhất 01 Sản phẩm khoa học hoặc Báo cáo tổng kết nghiệm thu kèm minh chứng!"
            )
        if gov["milestones_completed"] == 0:
            raise ValueError(
                "Chưa đủ điều kiện trình Nghiệm thu: Phải có ít nhất 01 mốc tiến độ chính đã được xác nhận Hoàn thành (100%)."
            )
        if gov["budget_exceeded"]:
            raise ValueError(
                "Không thể trình nghiệm thu khi tổng chi tiêu đang vượt trần dự toán được duyệt."
            )

    ts = now_iso()
    new_gate_status = project_row.get("gate_status") or "ACTIVE"
    if target_state == "COMPLETED":
        new_gate_status = "COMPLETED"
    elif target_state in ("SUSPENDED", "CANCELLED"):
        new_gate_status = target_state
    elif cur_st in ("SUSPENDED", "DRAFT") and target_state == "IN_PROGRESS":
        new_gate_status = "ACTIVE"

    conn.execute(
        """UPDATE rd_projects
           SET lifecycle_state = ?, extended_end_date = ?, review_comment = ?, gate_status = ?, updated_at = ?
           WHERE project_id = ?""",
        (target_state, new_ext_date, comment_clean or project_row.get("review_comment", ""), new_gate_status, ts, pid),
    )

    hist_id = next_numeric_id(conn, "rd_lifecycle_history", "history_id", "LCH-", pad=4)
    conn.execute(
        "INSERT INTO rd_lifecycle_history VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hist_id, pid, actor["user_id"], cur_st, target_state, comment_clean, ts),
    )
    conn.commit()
    return {
        "history_id": hist_id,
        "from_state": cur_st,
        "to_state": target_state,
        "to_state_label": LIFECYCLE_LABELS_VI.get(target_state, target_state),
    }


def build_research_dashboard_analytics(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Tổng hợp số liệu Dashboard Quản trị KH&CN toàn công ty (100% truy vấn trực tiếp từ SQLite)."""
    rows = [dict(r) for r in conn.execute("SELECT * FROM rd_projects ORDER BY project_id ASC").fetchall()]
    by_state: Dict[str, int] = {}
    by_level: Dict[str, int] = {}
    total_approved_vnd = 0.0
    total_spent_vnd = 0.0
    overdue_projects: List[Dict[str, Any]] = []
    budget_warning_projects: List[Dict[str, Any]] = []
    pending_review_count = 0
    total_outputs = 0

    for p in rows:
        st = p.get("lifecycle_state") or "IN_PROGRESS"
        lv = p.get("project_level") or "CAP_CONG_TY"
        by_state[st] = by_state.get(st, 0) + 1
        by_level[lv] = by_level.get(lv, 0) + 1

        if st in ("SUBMITTED", "UNDER_REVIEW", "PENDING_ACCEPTANCE"):
            pending_review_count += 1

        m = compute_project_governance_metrics(conn, p)
        g = m["governance_summary"]
        total_approved_vnd += g["approved_budget_vnd"]
        total_spent_vnd += g["total_spent_vnd"]
        total_outputs += g["scientific_outputs_count"]

        if g["overdue_milestones_count"] > 0 or g["project_is_overdue"]:
            overdue_projects.append({
                "project_id": p["project_id"],
                "title": p["title"],
                "overdue_milestones": g["overdue_milestones_count"],
                "effective_end_date": g["effective_end_date"],
            })
        if g["budget_near_ceiling"]:
            budget_warning_projects.append({
                "project_id": p["project_id"],
                "title": p["title"],
                "disbursement_pct": g["disbursement_pct"],
                "total_spent_vnd": g["total_spent_vnd"],
                "approved_budget_vnd": g["approved_budget_vnd"],
            })

    overall_disb_pct = round((total_spent_vnd / total_approved_vnd * 100.0), 1) if total_approved_vnd > 0 else 0.0
    return {
        "total_projects": len(rows),
        "pending_council_action_count": pending_review_count,
        "completed_count": by_state.get("COMPLETED", 0),
        "active_execution_count": by_state.get("IN_PROGRESS", 0) + by_state.get("MIDTERM_REPORTED", 0) + by_state.get("EXTENDED", 0),
        "total_approved_budget_vnd": round(total_approved_vnd, 2),
        "total_spent_vnd": round(total_spent_vnd, 2),
        "overall_disbursement_pct": overall_disb_pct,
        "total_scientific_outputs": total_outputs,
        "overdue_alerts_count": len(overdue_projects),
        "budget_warnings_count": len(budget_warning_projects),
        "overdue_projects": overdue_projects,
        "budget_warning_projects": budget_warning_projects,
        "by_lifecycle_state": by_state,
        "by_project_level": by_level,
        "lifecycle_labels": LIFECYCLE_LABELS_VI,
        "level_labels": PROJECT_LEVEL_LABELS_VI,
    }


def export_projects_report_csv(conn: sqlite3.Connection) -> bytes:
    """Xuất Báo cáo Tổng hợp Quản lý Đề tài KH&CN ra CSV có UTF-8 BOM mở chuẩn tiếng Việt trên Microsoft Excel."""
    rows = [dict(r) for r in conn.execute("SELECT * FROM rd_projects ORDER BY project_id ASC").fetchall()]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Mã Đề tài",
        "Tên Đề tài / Dự án NCKH",
        "Cấp Đề tài",
        "Năm",
        "Mảng Sản phẩm",
        "Chủ nhiệm Đề tài",
        "Trạng thái Vòng đời",
        "Stage-Gate ISO 13485",
        "Ngày Bắt đầu",
        "Ngày Kết thúc / Gia hạn",
        "Dự toán Được duyệt (VNĐ)",
        "Đã Giải ngân (VNĐ)",
        "Tỷ lệ Giải ngân (%)",
        "Số Nhân sự",
        "Tổng Đóng góp (%)",
        "Tiến độ Trung bình (%)",
        "Mốc Trễ hạn",
        "Số Sản phẩm KH&CN",
        "Cảnh báo Quản trị",
    ])
    for p in rows:
        lead = conn.execute("SELECT full_name FROM users WHERE user_id = ?", (p["lead_user_id"],)).fetchone()
        lead_name = f"{lead['full_name']} ({p['lead_user_id']})" if lead else p["lead_user_id"]
        g = compute_project_governance_metrics(conn, p)["governance_summary"]
        st = p.get("lifecycle_state") or "IN_PROGRESS"
        lv = p.get("project_level") or "CAP_CONG_TY"
        writer.writerow([
            p["project_id"],
            p["title"],
            PROJECT_LEVEL_LABELS_VI.get(lv, lv),
            p.get("research_year", 2026),
            p["product_line"],
            lead_name,
            LIFECYCLE_LABELS_VI.get(st, st),
            f"Gate {p['current_gate']}/5",
            p.get("start_date", ""),
            g["effective_end_date"],
            f"{g['approved_budget_vnd']:.0f}",
            f"{g['total_spent_vnd']:.0f}",
            f"{g['disbursement_pct']:.1f}%",
            g["total_members"],
            f"{g['total_contribution_pct']:.1f}%",
            f"{g['avg_progress_pct']:.1f}%",
            g["overdue_milestones_count"],
            g["scientific_outputs_count"],
            "; ".join(g["alerts"]) if g["alerts"] else "Bình thường",
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
