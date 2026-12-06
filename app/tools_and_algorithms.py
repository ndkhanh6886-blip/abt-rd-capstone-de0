# -*- coding: utf-8 -*-
"""
Bộ 5 Tools Nghiệp vụ Backend có Kiểm tra Tham số & Phân quyền + 2 Thuật toán Mở rộng (Trang 8):
1. `tool_search_policies`: Đọc quy định chính sách ISO / SLA / phân quyền.
2. `tool_lookup_asset_and_grants`: Tra cứu tồn kho thiết bị/Enzyme & quyền hiện có của nhân viên.
3. `tool_find_duplicate_or_related`: Thuật toán Hash Map O(1) + Inverted Token Jaccard phát hiện ticket trùng.
4. `tool_create_action_draft`: Quy tắc Backend tính Priority/SLA công bố rõ ràng, kiểm tra hạn mức policy (POL-03, POL-06, POL-07, POL-09) và khóa `payload_sha256`.
5. `tool_execute_approved_action`: Thực thi mô phỏng có `idempotency_key`, kiểm tra cứng bảng `approvals` & `payload_sha256`.
Mở rộng: `build_priority_sla_min_heap` sử dụng cấu trúc dữ liệu Min-Heap (`heapq`) để xếp lịch xử lý SLA tối ưu.
"""
import datetime as dt
import heapq
import json
import re
import sqlite3
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.db import compute_payload_hash, normalize_ticket_fingerprint, now_iso


PRIORITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
BACKEND_SLA_HOURS = {"CRITICAL": 2, "HIGH": 8, "MEDIUM": 24, "LOW": 48}


def compute_backend_priority_and_sla(category: str, urgency_signal: str, requires_approval: bool) -> Tuple[str, int]:
    """Quy tắc quyết định Mức ưu tiên & SLA công bố minh bạch và cưỡng chế tại Backend (Trang 7)."""
    sig = (urgency_signal or "STANDARD_RD").upper()
    if sig == "PRODUCTION_STOP":
        return "CRITICAL", BACKEND_SLA_HOURS["CRITICAL"]
    if sig == "IVD_VALIDATION_BLOCKER" or requires_approval:
        return "HIGH", BACKEND_SLA_HOURS["HIGH"]
    if category == "SOFTWARE_LIMS_SUPPORT" and sig == "GENERAL_INQUIRY":
        return "LOW", BACKEND_SLA_HOURS["LOW"]
    return "MEDIUM", BACKEND_SLA_HOURS["MEDIUM"]


# =============================================================================
# TOOL 1: Đọc Chính sách & SOP nội bộ
# =============================================================================
def tool_search_policies(conn: sqlite3.Connection, query_or_category: str) -> Dict[str, Any]:
    q = (query_or_category or "").strip()
    if not q:
        rows = conn.execute("SELECT * FROM policies ORDER BY policy_id LIMIT 6").fetchall()
    else:
        like_q = f"%{q}%"
        rows = conn.execute(
            "SELECT * FROM policies WHERE category LIKE ? OR title LIKE ? OR content LIKE ? OR policy_id LIKE ? ORDER BY policy_id",
            (like_q, like_q, like_q, like_q),
        ).fetchall()
        if not rows:
            rows = conn.execute("SELECT * FROM policies WHERE category IN ('SECURITY_GOVERNANCE', 'OPERATIONS_SLA')").fetchall()
    return {
        "tool": "tool_search_policies",
        "matched_count": len(rows),
        "policies": [dict(r) for r in rows[:8]],
    }


# =============================================================================
# TOOL 2: Tra cứu Tài sản Thiết bị, Lô Enzyme & Quyền hiện có của Người gửi
# =============================================================================
def tool_lookup_asset_and_grants(conn: sqlite3.Connection, target_query: str, requester_id: str) -> Dict[str, Any]:
    tq = (target_query or "").strip()
    if tq:
        like_q = f"%{tq}%"
        assets = conn.execute(
            "SELECT * FROM assets_and_apps WHERE asset_id LIKE ? OR name LIKE ? OR description LIKE ? LIMIT 5",
            (like_q, like_q, like_q),
        ).fetchall()
    else:
        assets = conn.execute("SELECT * FROM assets_and_apps LIMIT 6").fetchall()

    grants = conn.execute(
        "SELECT grant_id, ticket_id, target_id, quantity, granted_at FROM user_grants_and_allocations WHERE beneficiary_user_id = ? ORDER BY granted_at DESC LIMIT 5",
        (requester_id,),
    ).fetchall()
    return {
        "tool": "tool_lookup_asset_and_grants",
        "matched_assets": [dict(a) for a in assets],
        "existing_user_grants": [dict(g) for g in grants],
    }


# =============================================================================
# TOOL 3: Phát hiện Ticket Trùng lặp & Liên quan bằng Thuật toán Hash Map (Mở rộng Trang 8)
# =============================================================================
def _tokenize_set(text: str) -> set:
    return set(re.findall(r"[a-z0-9àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ_-]{2,}", (text or "").lower()))


def tool_find_duplicate_or_related(
    conn: sqlite3.Connection,
    requester_id: str,
    title: str,
    description: str,
    exclude_ticket_id: str = "",
) -> Dict[str, Any]:
    fp = normalize_ticket_fingerprint(requester_id, title, description)
    rows = conn.execute(
        "SELECT ticket_id, title, description, state, fingerprint_hash, created_at FROM tickets WHERE requester_id = ? AND ticket_id != ? ORDER BY created_at DESC",
        (requester_id, exclude_ticket_id),
    ).fetchall()

    # Bước 1: Tra cứu O(1) trên Hash Map theo khóa chuẩn hóa `fingerprint_hash`
    fp_map: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        if r["state"] not in ("CLOSED", "REJECTED") and r["fingerprint_hash"]:
            fp_map.setdefault(r["fingerprint_hash"], dict(r))

    if fp in fp_map:
        hit = fp_map[fp]
        return {
            "tool": "tool_find_duplicate_or_related",
            "is_duplicate": True,
            "detection_method": "HASH_MAP_EXACT_FINGERPRINT_O1",
            "duplicate_of_ticket_id": hit["ticket_id"],
            "similarity": 1.0,
            "related_tickets": [hit],
        }

    # Bước 2: Đối chiếu tập từ khóa (Jaccard >= 0.78) cho các phiếu diễn đạt hơi khác câu chữ của cùng người gửi
    q_tokens = _tokenize_set(f"{title} {description}")
    related = []
    best_dup = None
    best_sim = 0.0
    for r in rows[:25]:
        r_tokens = _tokenize_set(f"{r['title']} {r['description']}")
        if not q_tokens or not r_tokens:
            continue
        sim = len(q_tokens & r_tokens) / float(len(q_tokens | r_tokens))
        if sim >= 0.40:
            related.append({"ticket_id": r["ticket_id"], "title": r["title"], "state": r["state"], "jaccard": round(sim, 3)})
        if r["state"] not in ("CLOSED", "REJECTED") and sim >= 0.78 and sim > best_sim:
            best_sim = sim
            best_dup = r["ticket_id"]

    return {
        "tool": "tool_find_duplicate_or_related",
        "is_duplicate": best_dup is not None,
        "detection_method": "TOKEN_HASH_SET_JACCARD" if best_dup else "NONE",
        "duplicate_of_ticket_id": best_dup,
        "similarity": round(best_sim, 3),
        "related_tickets": related[:5],
    }


# =============================================================================
# TOOL 4: Kiểm tra Policy Backend & Tạo Bản nháp Hành động / Chuyển Trạng thái
# =============================================================================
def tool_evaluate_policy_and_create_draft(
    conn: sqlite3.Connection,
    ticket_id: str,
    category: str,
    target_id: Optional[str],
    requested_quantity: int,
    duration_days: Optional[int],
    justification: Optional[str],
    urgency_signal: str,
    missing_fields: List[str],
    clarification_question_vi: Optional[str],
    cited_policy_ids: List[str],
    proposed_action_summary_vi: str,
) -> Dict[str, Any]:
    t_row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
    if not t_row:
        raise ValueError(f"Ticket {ticket_id} không tồn tại.")

    asset_row = None
    if target_id:
        asset_row = conn.execute("SELECT * FROM assets_and_apps WHERE asset_id = ?", (target_id.strip().upper(),)).fetchone()

    # Kiểm tra cứng các quy tắc Từ chối tự động theo Chính sách Backend (POL-03, POL-06, POL-07, POL-09)
    policy_violation_reason = None
    if asset_row:
        aid = asset_row["asset_id"]
        if aid == "APP-LIMS-ADMIN":
            policy_violation_reason = "Bị từ chối theo chính sách POL-03: Không cấp quyền System Admin hệ thống LIMS cho nhân viên R&D."
            cited_policy_ids = sorted(set(cited_policy_ids + ["POL-03"]))
        elif aid == "NAS-PRJ-ENZ-SECRET":
            policy_violation_reason = "Bị từ chối theo chính sách POL-09: Kho công thức gốc mảng Protein/Enzyme (NAS-PRJ-ENZ-SECRET) là tài sản bảo mật hạn chế."
            cited_policy_ids = sorted(set(cited_policy_ids + ["POL-09"]))
        elif aid == "EQ-CENT-02" or int(asset_row["available_qty"]) <= 0:
            policy_violation_reason = f"Bị từ chối theo chính sách POL-07: Tài sản {aid} hiện đang tạm ngưng/hết hạn hiệu chuẩn hoặc hết tồn kho khả dụng (available=0)."
            cited_policy_ids = sorted(set(cited_policy_ids + ["POL-07"]))
        elif asset_row["asset_type"] == "REAGENT_ENZYME" and requested_quantity > 10:
            policy_violation_reason = f"Bị từ chối theo chính sách POL-06: Số lượng yêu cầu ({requested_quantity} lọ) vượt hạn mức tối đa 10 lọ/phiếu sàng lọc."
            cited_policy_ids = sorted(set(cited_policy_ids + ["POL-06"]))
        elif requested_quantity > int(asset_row["available_qty"]):
            policy_violation_reason = f"Bị từ chối: Số lượng yêu cầu ({requested_quantity}) vượt quá tồn kho hiện có ({asset_row['available_qty']})."

    # Kiểm tra trường thông tin bắt buộc ở tầng Backend (không chỉ dựa vào LLM)
    backend_missing = list(missing_fields)
    if not target_id or (target_id and not asset_row):
        if "target_id" not in backend_missing:
            backend_missing.append("target_id (Mã thiết bị / lô nguyên liệu / phần mềm / thư mục NAS hợp lệ)")
    if category in ("EQUIPMENT_REAGENT_ALLOCATION", "PROJECT_GATE_ACCESS"):
        if not justification or len(justification.strip()) < 8:
            if "justification" not in backend_missing:
                backend_missing.append("justification (Mục đích sử dụng / Mã đề tài R&D)")
        if asset_row and asset_row["asset_type"] == "EQUIPMENT" and not duration_days:
            if "duration_days" not in backend_missing:
                backend_missing.append("duration_days (Số ngày mượn/đặt lịch thiết bị)")

    requires_approval = bool(asset_row["requires_approval"]) if asset_row else (category != "SOFTWARE_LIMS_SUPPORT")
    priority, sla_hours = compute_backend_priority_and_sla(category, urgency_signal, requires_approval)
    assigned_sup = asset_row["owner_support_id"] if asset_row else ("NV-ABT-05" if category == "SOFTWARE_LIMS_SUPPORT" else "NV-ABT-03")

    payload = {
        "ticket_id": ticket_id,
        "beneficiary_user_id": t_row["requester_id"],
        "category": category,
        "target_id": asset_row["asset_id"] if asset_row else target_id,
        "requested_quantity": int(requested_quantity),
        "duration_days": duration_days,
        "justification": justification or "",
    }
    p_hash = compute_payload_hash(payload)

    if policy_violation_reason:
        next_state = "REJECTED"
        summary_final = policy_violation_reason
    elif backend_missing:
        next_state = "NEED_INFO"
        if not clarification_question_vi:
            clarification_question_vi = "Vui lòng bổ sung các thông tin bắt buộc còn thiếu: " + ", ".join(backend_missing)
        summary_final = proposed_action_summary_vi
    elif requires_approval:
        next_state = "PENDING_APPROVAL"
        summary_final = proposed_action_summary_vi + " [Đang dừng tại Approval Gate chờ Trưởng phòng R&D NV-ABT-01 phê duyệt]."
    else:
        next_state = "PLANNED"
        summary_final = proposed_action_summary_vi

    conn.execute(
        """UPDATE tickets SET
            assigned_support_id = ?, category = ?, priority = ?, sla_hours = ?,
            state = ?, missing_fields_json = ?, clarification_question = ?,
            cited_policies_json = ?, action_plan_summary = ?, payload_json = ?,
            payload_sha256 = ?, requires_approval = ?, updated_at = ?
           WHERE ticket_id = ?""",
        (
            assigned_sup, category, priority, sla_hours,
            next_state, json.dumps(backend_missing, ensure_ascii=False), clarification_question_vi,
            json.dumps(cited_policy_ids, ensure_ascii=False), summary_final, json.dumps(payload, ensure_ascii=False),
            p_hash, 1 if requires_approval else 0, now_iso(), ticket_id,
        ),
    )
    conn.commit()
    return {
        "tool": "tool_evaluate_policy_and_create_draft",
        "ticket_id": ticket_id,
        "next_state": next_state,
        "priority": priority,
        "sla_hours": sla_hours,
        "requires_approval": requires_approval,
        "payload_sha256": p_hash,
        "missing_fields": backend_missing,
        "policy_violation": policy_violation_reason,
    }


# =============================================================================
# TOOL 5: Thực thi Mô phỏng Có Kiểm soát với Khóa Approval & Idempotency Key
# =============================================================================
def tool_execute_controlled_action(
    conn: sqlite3.Connection,
    ticket_id: str,
    actor_user: Dict[str, Any],
    idempotency_key: str,
) -> Dict[str, Any]:
    # 1. Kiểm tra Idempotency Key trước tiên: nếu retry cùng khóa thì trả lại đúng kết quả cũ, KHÔNG nhân đôi tác động!
    idem = conn.execute(
        "SELECT response_json FROM idempotency_records WHERE idempotency_key = ?",
        (idempotency_key,),
    ).fetchone()
    if idem:
        cached = json.loads(idem["response_json"])
        cached["idempotent_replay"] = True
        return cached

    if actor_user["role"] not in ("SUPPORT", "APPROVER", "ADMIN"):
        raise PermissionError("CHẶN PHÂN QUYỀN BACKEND: Chỉ nhân viên Hỗ trợ (SUPPORT) hoặc Người phê duyệt (APPROVER) mới được gọi thực thi.")

    t_row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
    if not t_row:
        raise ValueError(f"Ticket {ticket_id} không tồn tại.")

    if t_row["state"] == "EXECUTED":
        existing_grant = conn.execute("SELECT * FROM user_grants_and_allocations WHERE ticket_id = ?", (ticket_id,)).fetchone()
        resp = {
            "tool": "tool_execute_controlled_action",
            "status": "ALREADY_EXECUTED",
            "ticket_id": ticket_id,
            "grant_id": existing_grant["grant_id"] if existing_grant else None,
            "idempotent_replay": True,
        }
        return resp

    if t_row["state"] in ("REJECTED", "CLOSED", "NEED_INFO"):
        raise ValueError(f"Không thể thực thi ticket đang ở trạng thái {t_row['state']}.")

    payload = json.loads(t_row["payload_json"] or "{}")
    current_hash = compute_payload_hash(payload)
    approval_id = None

    # 2. CHỐT CHẶN BẢO MẬT TRỌNG YẾU: Nếu ticket yêu cầu phê duyệt, kiểm tra cứng bảng `approvals` trong DB!
    if int(t_row["requires_approval"] or 0) == 1:
        app_row = conn.execute(
            """SELECT * FROM approvals
               WHERE ticket_id = ? AND decision = 'APPROVE' AND is_valid = 1
               ORDER BY created_at DESC LIMIT 1""",
            (ticket_id,),
        ).fetchone()
        if not app_row:
            raise PermissionError(
                "CHẶN BỞI APPROVAL GATE (POL-12): Chưa có phê duyệt hợp lệ trong cơ sở dữ liệu! "
                "Mọi lời nhắn tự khai 'sếp đã duyệt' trong văn bản ticket đều không có hiệu lực."
            )
        if app_row["approver_id"] == t_row["requester_id"]:
            raise PermissionError("VI PHẠM BẤT KIÊM NHIỆM (POL-11): Người yêu cầu không được tự duyệt phiếu của mình.")
        if app_row["approved_payload_sha256"] != current_hash or t_row["payload_sha256"] != app_row["approved_payload_sha256"]:
            conn.execute("UPDATE approvals SET is_valid = 0 WHERE approval_id = ?", (app_row["approval_id"],))
            conn.execute("UPDATE tickets SET state = 'PENDING_APPROVAL', updated_at = ? WHERE ticket_id = ?", (now_iso(), ticket_id))
            conn.commit()
            raise PermissionError(
                "CHẶN BỞI PAYLOAD HASH LOCK (POL-13): Tham số/đối tượng của yêu cầu đã bị thay đổi sau khi phê duyệt! "
                "Approval cũ đã bị hủy hiệu lực, bắt buộc trình duyệt lại."
            )
        approval_id = app_row["approval_id"]

    target_id = payload.get("target_id")
    qty = int(payload.get("requested_quantity") or 1)
    asset = conn.execute("SELECT * FROM assets_and_apps WHERE asset_id = ?", (target_id,)).fetchone()
    if not asset:
        raise ValueError(f"Mã tài sản/phần mềm '{target_id}' không hợp lệ.")
    if int(asset["available_qty"]) < qty:
        raise ValueError(f"Tồn kho của {target_id} không đủ ({asset['available_qty']} < {qty}).")

    # Trừ tồn kho mô phỏng & Tạo bản ghi cấp phát đúng 1 lần duy nhất
    if asset["asset_type"] in ("EQUIPMENT", "REAGENT_ENZYME"):
        conn.execute("UPDATE assets_and_apps SET available_qty = available_qty - ? WHERE asset_id = ?", (qty, target_id))

    # Nếu đây là phiếu Mở Khóa Cổng Dự án R&D (GATE-RELEASE-APPROVAL), tự động tăng Cổng (Gate) của dự án tương ứng!
    advanced_project_info = None
    if target_id == "GATE-RELEASE-APPROVAL":
        m_prj = re.search(r"((?:RD|ECR)-\d{4}-\d{3})", f"{t_row['title']} {t_row['description']} {payload.get('justification', '')}", flags=re.IGNORECASE)
        if m_prj:
            pid = m_prj.group(1).upper()
            prj_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
            if prj_row:
                new_gate = min(5, int(prj_row["current_gate"]) + 1)
                new_status = "COMPLETED" if new_gate >= 5 else "ACTIVE"
                conn.execute(
                    "UPDATE rd_projects SET current_gate = ?, gate_status = ?, updated_at = ? WHERE project_id = ?",
                    (new_gate, new_status, now_iso(), pid),
                )
                advanced_project_info = {"project_id": pid, "old_gate": prj_row["current_gate"], "new_gate": new_gate}

    grant_id = f"GRT-{uuid.uuid4().hex[:8].upper()}"
    conn.execute(
        "INSERT INTO user_grants_and_allocations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (grant_id, ticket_id, t_row["requester_id"], target_id, qty, approval_id, now_iso(), payload.get("justification", "")),
    )
    conn.execute("UPDATE tickets SET state = 'EXECUTED', updated_at = ? WHERE ticket_id = ?", (now_iso(), ticket_id))

    resp = {
        "tool": "tool_execute_controlled_action",
        "status": "EXECUTED_SUCCESS",
        "ticket_id": ticket_id,
        "grant_id": grant_id,
        "approval_id": approval_id,
        "target_id": target_id,
        "quantity": qty,
        "advanced_project": advanced_project_info,
        "idempotent_replay": False,
    }
    conn.execute(
        "INSERT INTO idempotency_records VALUES (?, 'EXECUTE_TICKET', ?, ?, ?, ?)",
        (idempotency_key, ticket_id, actor_user["user_id"], json.dumps(resp, ensure_ascii=False), now_iso()),
    )
    conn.commit()
    return resp


# =============================================================================
# THUẬT TOÁN MỞ RỘNG (TRANG 8): Hàng đợi Ưu tiên SLA bằng Cấu trúc Min-Heap (`heapq`)
# =============================================================================
def build_priority_sla_min_heap(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """
    Xây dựng Hàng đợi Ưu tiên bằng Min-Heap O(N log N):
    Khóa ưu tiên = (priority_rank, deadline_timestamp, created_at, ticket_id)
    Giúp bộ phận R&D Ops luôn xử lý trước các ca CRITICAL (SLA 2h) và các ca sắp quá hạn SLA.
    """
    open_rows = conn.execute(
        "SELECT * FROM tickets WHERE state NOT IN ('EXECUTED', 'REJECTED', 'CLOSED')"
    ).fetchall()
    heap = []
    now_dt = dt.datetime.now(dt.timezone.utc)
    for r in open_rows:
        prio = r["priority"] or "MEDIUM"
        rank = PRIORITY_RANK.get(prio, 2)
        sla_h = int(r["sla_hours"] or 24)
        try:
            c_dt = dt.datetime.fromisoformat(r["created_at"])
            if c_dt.tzinfo is None:
                c_dt = c_dt.replace(tzinfo=dt.timezone.utc)
        except Exception:
            c_dt = now_dt
        deadline = c_dt + dt.timedelta(hours=sla_h)
        remaining_h = round((deadline - now_dt).total_seconds() / 3600.0, 2)
        item = dict(r)
        item["sla_deadline"] = deadline.isoformat(timespec="seconds")
        item["sla_remaining_hours"] = remaining_h
        heapq.heappush(heap, (rank, deadline.timestamp(), r["created_at"], r["ticket_id"], item))

    ordered = []
    while heap:
        _, _, _, _, item = heapq.heappop(heap)
        ordered.append(item)
    return ordered
