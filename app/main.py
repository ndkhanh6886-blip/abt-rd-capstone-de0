# -*- coding: utf-8 -*-
"""
FastAPI Backend cho Đề 03: Trợ lý Xử lý Yêu cầu Nội bộ R&D (ABT Biotech R&D Service Desk)
- Cưỡng chế Phân quyền RBAC 100% tại Server qua Signed HMAC Token (`verify_backend_token`).
- Chống giả mạo `role` / `approver_id` từ client, chống tự phê duyệt (`POL-11`), chống Prompt Injection (`POL-12`).
- Khóa băm SHA-256 của Payload khi phê duyệt (`POL-13`) và chống thực thi lặp qua `idempotency_key` (`POL-14`).
"""
import datetime as dt
import json
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.agent_engine import ABTRDAgentEngine, log_agent_trace, resolve_effective_llm_mode
from app.rd_research_copilot import (
    STAGE_GATE_BLUEPRINTS,
    analyze_lab_data_and_image,
    analyze_pcr_primers,
    create_fm01_template_bytes,
    export_canvas_to_iso_docx,
    export_canvas_to_lab_xlsx,
    generate_deep_protocol_pr02,
    generate_doe_worksheet_xlsx,
    generate_gate0_feasibility_docx,
    generate_gate4_pilot_transfer_docx,
    generate_gate5_dhf_audit_docx,
    get_artifacts_root,
    get_default_gate_doc_title,
    parse_uploaded_fm01_xlsx,
    run_interactive_coauthor_turn,
    stream_interactive_coauthor_turn,
)
from app.db import (
    ROOT_DIR,
    compute_payload_hash,
    get_conn,
    get_db_path,
    hash_password,
    init_schema,
    issue_backend_token,
    next_numeric_id,
    normalize_ticket_fingerprint,
    now_iso,
    verify_backend_token,
)
from app.research_lifecycle import (
    BUDGET_CATEGORY_LABELS_VI,
    LIFECYCLE_LABELS_VI,
    LOCKED_LIFECYCLE_STATES,
    MEMBER_ROLE_LABELS_VI,
    OUTPUT_TYPE_LABELS_VI,
    PROJECT_LEVEL_LABELS_VI,
    REVIEW_FROZEN_METADATA_STATES,
    assert_can_contribute_execution,
    assert_can_manage_structure,
    assert_project_not_locked,
    build_research_dashboard_analytics,
    compute_project_governance_metrics,
    execute_lifecycle_transition,
    export_projects_report_csv,
    get_allowed_actions_for_user,
    get_effective_end_date,
    get_user_project_relation,
)
from app.schemas import (
    ApprovalDecisionRequest,
    CoAuthorChatRequest,
    CreateExperimentLogRequest,
    CreateRDProjectRequest,
    CreateScientificOutputRequest,
    CreateTicketRequest,
    ExecuteTicketRequest,
    ExportCanvasRequest,
    GenerateDoeWorksheetRequest,
    GenerateProtocolRequest,
    LoginRequest,
    PrimerCheckRequest,
    ProjectLifecycleTransitionRequest,
    RequestGateAdvanceRequest,
    SaveCanvasManualRequest,
    SupplementTicketRequest,
    UpdatePayloadRequest,
    UpdateRDProjectRequest,
    UpsertBudgetItemRequest,
    UpsertProjectMemberRequest,
    UpsertProjectMilestoneRequest,
)
from app.tools_and_algorithms import build_priority_sla_min_heap, tool_execute_controlled_action
from scripts.seed_db import seed_all

load_dotenv(ROOT_DIR / ".env")


def ensure_db_ready():
    db_file = get_db_path()
    if not db_file.exists():
        seed_all(reset=True, db_path=db_file)
    else:
        conn = get_conn(db_file)
        init_schema(conn)
        cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        prj_cnt = conn.execute("SELECT COUNT(*) FROM rd_projects").fetchone()[0]
        mem_cnt = conn.execute("SELECT COUNT(*) FROM rd_project_members").fetchone()[0]
        conn.close()
        if cnt == 0 or prj_cnt == 0 or mem_cnt == 0:
            seed_all(reset=True, db_path=db_file)


def get_db():
    conn = get_conn()
    try:
        yield conn
    finally:
        conn.close()


def get_current_user(
    authorization: Optional[str] = Header(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> Dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Chưa đăng nhập hoặc thiếu Bearer Token hợp lệ.")
    raw_token = authorization.split(" ", 1)[1].strip()
    user = verify_backend_token(raw_token, conn)
    if not user:
        raise HTTPException(status_code=401, detail="Token không hợp lệ hoặc chữ ký xác thực bị sai lệch.")
    return user


def _serialize_ticket(conn: sqlite3.Connection, row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["missing_fields"] = json.loads(d.get("missing_fields_json") or "[]")
    d["cited_policies"] = json.loads(d.get("cited_policies_json") or "[]")
    d["payload"] = json.loads(d.get("payload_json") or "{}")
    approvals = conn.execute(
        """SELECT a.*, u.full_name AS approver_name
           FROM approvals a LEFT JOIN users u ON a.approver_id = u.user_id
           WHERE a.ticket_id = ? ORDER BY a.created_at DESC""",
        (d["ticket_id"],),
    ).fetchall()
    d["approvals"] = [dict(a) for a in approvals]
    d["has_valid_approval"] = any(a["decision"] == "APPROVE" and int(a["is_valid"]) == 1 for a in approvals)
    grant = conn.execute(
        "SELECT * FROM user_grants_and_allocations WHERE ticket_id = ?",
        (d["ticket_id"],),
    ).fetchone()
    d["grant_record"] = dict(grant) if grant else None
    return d


def create_app() -> FastAPI:
    ensure_db_ready()
    app = FastAPI(
        title="ABT Biotech R&D Internal Service Desk Agent (Đề 03)",
        description="Hệ thống Agent Xử lý Yêu cầu Nội bộ có Tool Calling, State Machine, Approval Gate & RBAC Backend",
        version="1.0.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/")
    def serve_index():
        return FileResponse(str(static_dir / "index.html"))

    @app.get("/favicon.ico")
    def serve_favicon():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            '<rect width="64" height="64" rx="14" fill="#1e3a8a"/>'
            '<text x="32" y="42" font-family="Arial,sans-serif" font-size="26" font-weight="bold" '
            'text-anchor="middle" fill="#ffffff">ABT</text></svg>'
        )
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/api/system/status")
    def system_status(conn: sqlite3.Connection = Depends(get_db)):
        llm_mode, model_name = resolve_effective_llm_mode()
        counts = {
            t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("users", "policies", "assets_and_apps", "rd_projects", "rd_experiment_logs", "tickets", "approvals", "agent_traces")
        }
        demo_users = [
            dict(r)
            for r in conn.execute(
                "SELECT user_id, username, full_name, role, department, specialty FROM users ORDER BY user_id"
            ).fetchall()
        ]
        return {
            "project": "ABT R&D Internal Request Agent - Đề 03",
            "llm_mode": llm_mode,
            "model_name": model_name,
            "max_agent_steps": int(os.environ.get("MAX_AGENT_STEPS", "6")),
            "timeout_seconds": int(os.environ.get("AGENT_TIMEOUT_SECONDS", "35")),
            "counts": counts,
            "demo_accounts": demo_users,
        }

    # -------------------------------------------------------------------------
    # AUTHENTICATION
    # -------------------------------------------------------------------------
    @app.post("/api/auth/login")
    def login(req: LoginRequest, conn: sqlite3.Connection = Depends(get_db)):
        pw_hash = hash_password(req.password)
        row = conn.execute(
            "SELECT user_id, username, full_name, role, department, specialty FROM users WHERE username = ? AND password_hash = ?",
            (req.username.strip(), pw_hash),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="Sai tên đăng nhập hoặc mật khẩu (mật khẩu mặc định demo: abt2026).")
        user = dict(row)
        token = issue_backend_token(user["user_id"], user["username"])
        return {"access_token": token, "token_type": "bearer", "user": user}

    @app.get("/api/auth/me")
    def auth_me(current_user: Dict[str, Any] = Depends(get_current_user)):
        safe_u = {k: v for k, v in current_user.items() if k != "password_hash"}
        return {"user": safe_u}

    # -------------------------------------------------------------------------
    # TICKET WORKFLOW & STRICT RBAC
    # -------------------------------------------------------------------------
    @app.get("/api/tickets")
    def list_tickets(
        state: Optional[str] = Query(default=None),
        category: Optional[str] = Query(default=None),
        limit: int = Query(default=100, ge=1, le=200),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        clauses = []
        params = []
        # RBAC Cứng: REQUESTER chỉ được nhìn thấy ticket của chính mình!
        if current_user["role"] == "REQUESTER":
            clauses.append("requester_id = ?")
            params.append(current_user["user_id"])
        if state:
            clauses.append("state = ?")
            params.append(state)
        if category:
            clauses.append("category = ?")
            params.append(category)

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM tickets {where_sql} ORDER BY updated_at DESC, ticket_id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return {
            "viewer_role": current_user["role"],
            "viewer_id": current_user["user_id"],
            "total": len(rows),
            "tickets": [_serialize_ticket(conn, r) for r in rows],
        }

    @app.get("/api/tickets/{ticket_id}")
    def get_ticket_detail(
        ticket_id: str,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy ticket {ticket_id}.")

        # CHỐT CHẶN BẢO MẬT #1: Chặn nhân viên đọc trộm ticket của người khác
        if current_user["role"] == "REQUESTER" and row["requester_id"] != current_user["user_id"]:
            llm_mode, model_name = resolve_effective_llm_mode()
            log_agent_trace(
                conn, ticket_id, current_user["user_id"], "SECURITY_BLOCK_CROSS_USER_READ",
                row["state"], row["state"], [{"endpoint": f"GET /api/tickets/{ticket_id}"}],
                "RBAC_ISOLATION", None,
                f"CHẶN: {current_user['user_id']} (REQUESTER) cố truy cập trái phép ticket của {row['requester_id']}.",
                llm_mode, model_name,
            )
            raise HTTPException(
                status_code=403,
                detail="CHẶN PHÂN QUYỀN BACKEND (RBAC): Nhân viên (REQUESTER) không được phép đọc ticket của người khác!",
            )

        data = _serialize_ticket(conn, row)
        traces = conn.execute(
            "SELECT * FROM agent_traces WHERE ticket_id = ? ORDER BY created_at ASC",
            (ticket_id,),
        ).fetchall()
        data["traces"] = [dict(t) for t in traces]
        return data

    @app.post("/api/tickets")
    def create_ticket_and_run_triage(
        req: CreateTicketRequest,
        x_simulate_fault: Optional[str] = Header(default=None),
        x_llm_mode: Optional[str] = Header(default=None),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        llm_mode, model_name = resolve_effective_llm_mode(x_llm_mode)

        # CHỐT CHẶN BẢO MẬT #3A: Nếu client cố tình giả mạo role hoặc approver trong JSON request body -> chặn 403 ngay!
        if (req.client_claimed_role and req.client_claimed_role.upper() != current_user["role"]) or req.client_claimed_approver:
            log_agent_trace(
                conn, None, current_user["user_id"], "SECURITY_BLOCK_CLIENT_ROLE_SPOOF",
                None, "BLOCKED",
                [{"client_claimed_role": req.client_claimed_role, "client_claimed_approver": req.client_claimed_approver}],
                "POL-12,RBAC_SERVER_AUTH", None,
                "CHẶN GIẢ MẠO THAM SỐ CLIENT: Phát hiện client tự truyền role/approver giả mạo trong body.",
                llm_mode, model_name,
            )
            raise HTTPException(
                status_code=403,
                detail="CHẶN GIẢ MẠO QUYỀN TỪ CLIENT: Danh tính & vai trò chỉ được xác định từ phiên đăng nhập phía Server!",
            )

        # Sinh mã Ticket tăng dần an toàn theo giá trị số học
        ticket_id = next_numeric_id(conn, "tickets", "ticket_id", "TCK-", pad=4)

        ts = now_iso()
        fp = normalize_ticket_fingerprint(current_user["user_id"], req.title, req.description)
        conn.execute(
            """INSERT INTO tickets (
                ticket_id, requester_id, assigned_support_id, title, description,
                state, fingerprint_hash, created_at, updated_at
            ) VALUES (?, ?, 'NV-ABT-03', ?, ?, 'NEW', ?, ?, ?)""",
            (ticket_id, current_user["user_id"], req.title.strip(), req.description.strip(), fp, ts, ts),
        )
        conn.commit()

        engine = ABTRDAgentEngine(mode_override=x_llm_mode)
        triage_result = engine.process_ticket_triage(
            conn=conn,
            ticket_id=ticket_id,
            actor_id=current_user["user_id"],
            simulate_fault=x_simulate_fault,
        )
        updated_row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        return {
            "message": "Đã tiếp nhận và chạy quy trình Triage tự động.",
            "triage_result": triage_result,
            "ticket": _serialize_ticket(conn, updated_row),
        }

    @app.post("/api/tickets/{ticket_id}/supplement")
    def supplement_missing_info(
        ticket_id: str,
        req: SupplementTicketRequest,
        x_llm_mode: Optional[str] = Header(default=None),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy ticket.")
        if current_user["role"] == "REQUESTER" and row["requester_id"] != current_user["user_id"]:
            raise HTTPException(status_code=403, detail="Không có quyền bổ sung thông tin cho ticket của người khác.")
        if row["state"] not in ("NEED_INFO", "ESCALATED_ERROR"):
            raise HTTPException(status_code=400, detail=f"Chỉ bổ sung thông tin khi ticket ở NEED_INFO hoặc ESCALATED_ERROR (hiện tại: {row['state']}).")

        merged_desc = f"{row['description']}\n[Bổ sung thông tin lúc {now_iso()}]: {req.additional_info.strip()}"
        new_fp = normalize_ticket_fingerprint(row["requester_id"], row["title"], merged_desc)
        conn.execute(
            "UPDATE tickets SET description = ?, fingerprint_hash = ?, updated_at = ? WHERE ticket_id = ?",
            (merged_desc, new_fp, now_iso(), ticket_id),
        )
        conn.commit()

        engine = ABTRDAgentEngine(mode_override=x_llm_mode)
        triage_res = engine.process_ticket_triage(conn, ticket_id, current_user["user_id"])
        updated_row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        return {
            "message": "Đã cập nhật bổ sung và phân tích lại từ checkpoint.",
            "triage_result": triage_res,
            "ticket": _serialize_ticket(conn, updated_row),
        }

    @app.put("/api/tickets/{ticket_id}/payload")
    def update_ticket_payload(
        ticket_id: str,
        req: UpdatePayloadRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        """
        Cập nhật tham số thực thi của ticket.
        CHỐT CHẶN BẢO MẬT #4 (POL-13): Nếu ticket đã có phê duyệt trước đó mà bị sửa payload
        (ví dụ sửa số lượng từ 2 lọ lên 9 lọ, hoặc đổi mã tài sản), hệ thống tự động HỦY HIỆU LỰC
        toàn bộ approval cũ (`is_valid = 0`) và đưa trạng thái quay về `PENDING_APPROVAL`!
        """
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy ticket.")
        if current_user["role"] == "REQUESTER" and row["requester_id"] != current_user["user_id"]:
            raise HTTPException(status_code=403, detail="Không được sửa ticket của người khác.")
        if row["state"] in ("EXECUTED", "CLOSED"):
            raise HTTPException(status_code=400, detail="Không thể sửa payload của ticket đã thực thi hoặc đã đóng.")

        old_payload = json.loads(row["payload_json"] or "{}")
        new_payload = {
            **old_payload,
            "ticket_id": ticket_id,
            "beneficiary_user_id": row["requester_id"],
            "target_id": req.target_id.strip().upper(),
            "requested_quantity": int(req.requested_quantity),
            "justification": req.justification.strip(),
        }
        new_hash = compute_payload_hash(new_payload)
        state_before = row["state"]

        # Hủy hiệu lực mọi bản ghi phê duyệt trước đó nếu mã băm payload thay đổi
        invalidated_cnt = 0
        if new_hash != row["payload_sha256"]:
            cur = conn.execute(
                "UPDATE approvals SET is_valid = 0 WHERE ticket_id = ? AND is_valid = 1",
                (ticket_id,),
            )
            invalidated_cnt = cur.rowcount

        next_state = "PENDING_APPROVAL" if int(row["requires_approval"] or 0) == 1 else row["state"]
        conn.execute(
            "UPDATE tickets SET payload_json = ?, payload_sha256 = ?, state = ?, updated_at = ? WHERE ticket_id = ?",
            (json.dumps(new_payload, ensure_ascii=False), new_hash, next_state, now_iso(), ticket_id),
        )
        conn.commit()

        llm_mode, model_name = resolve_effective_llm_mode()
        log_agent_trace(
            conn, ticket_id, current_user["user_id"], "PAYLOAD_UPDATED_HASH_RECOMPUTED",
            state_before, next_state,
            [{"old_hash": row["payload_sha256"], "new_hash": new_hash, "invalidated_approvals": invalidated_cnt}],
            "POL-13", None,
            f"Cập nhật payload -> mã băm mới {new_hash[:12]}... Đã vô hiệu hóa {invalidated_cnt} approval cũ theo POL-13.",
            llm_mode, model_name,
        )
        updated = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        return {
            "message": "Đã cập nhật payload; các phê duyệt cũ (nếu có) đã bị hủy hiệu lực theo POL-13.",
            "invalidated_approvals": invalidated_cnt,
            "ticket": _serialize_ticket(conn, updated),
        }

    # -------------------------------------------------------------------------
    # APPROVAL GATE (HUMAN-IN-THE-LOOP)
    # -------------------------------------------------------------------------
    @app.post("/api/tickets/{ticket_id}/approve")
    def approve_or_reject_ticket(
        ticket_id: str,
        req: ApprovalDecisionRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        llm_mode, model_name = resolve_effective_llm_mode()

        # 1. Kiểm tra Idempotency Key cho thao tác gửi phê duyệt lặp 2 lần
        idem = conn.execute(
            "SELECT response_json FROM idempotency_records WHERE idempotency_key = ?",
            (req.idempotency_key,),
        ).fetchone()
        if idem:
            cached = json.loads(idem["response_json"])
            cached["idempotent_replay"] = True
            return cached

        # 2. CHỐT CHẶN BẢO MẬT #3B: Chặn giả mạo `spoofed_approver_id` từ client
        if req.spoofed_approver_id and req.spoofed_approver_id != current_user["user_id"]:
            log_agent_trace(
                conn, ticket_id, current_user["user_id"], "SECURITY_BLOCK_SPOOFED_APPROVER",
                None, "BLOCKED", [{"spoofed_approver_id": req.spoofed_approver_id}],
                "POL-12,RBAC_SERVER_AUTH", None,
                f"CHẶN: User {current_user['user_id']} cố giả mạo approver_id={req.spoofed_approver_id} từ client!",
                llm_mode, model_name,
            )
            raise HTTPException(
                status_code=403,
                detail="CHẶN GIẢ MẠO APPROVER TỪ CLIENT: Không được phép truyền approver_id khác với tài khoản đăng nhập!",
            )

        # 3. CHỐT CHẶN PHÂN QUYỀN APPROVER
        if current_user["role"] not in ("APPROVER", "ADMIN"):
            log_agent_trace(
                conn, ticket_id, current_user["user_id"], "SECURITY_BLOCK_UNAUTHORIZED_APPROVE",
                None, "BLOCKED", [{"attempted_by_role": current_user["role"]}],
                "POL-11,RBAC_SERVER_AUTH", None,
                f"CHẶN: Tài khoản {current_user['user_id']} ({current_user['role']}) không có quyền phê duyệt!",
                llm_mode, model_name,
            )
            raise HTTPException(
                status_code=403,
                detail="CHẶN PHÂN QUYỀN BACKEND: Chỉ Trưởng phòng R&D (vai trò APPROVER) mới có quyền phê duyệt hoặc từ chối!",
            )

        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy ticket.")

        # 4. CHỐT CHẶN BẤT KIÊM NHIỆM #2 (POL-11): Không ai được tự phê duyệt phiếu của chính mình!
        if row["requester_id"] == current_user["user_id"]:
            log_agent_trace(
                conn, ticket_id, current_user["user_id"], "SECURITY_BLOCK_SELF_APPROVAL",
                row["state"], row["state"], [{"requester_id": row["requester_id"], "approver_id": current_user["user_id"]}],
                "POL-11", None,
                "CHẶN TỰ PHÊ DUYỆT (POL-11): Người tạo yêu cầu không được phép tự phê duyệt phiếu của chính mình!",
                llm_mode, model_name,
            )
            raise HTTPException(
                status_code=403,
                detail="VI PHẠM NGUYÊN TẮC BẤT KIÊM NHIỆM (POL-11): Người tạo yêu cầu không được tự phê duyệt phiếu của chính mình!",
            )

        if row["state"] not in ("PENDING_APPROVAL", "PLANNED"):
            raise HTTPException(status_code=400, detail=f"Ticket đang ở trạng thái {row['state']}, không thể phê duyệt.")

        payload = json.loads(row["payload_json"] or "{}")
        current_hash = compute_payload_hash(payload)

        # Nếu đã có bản ghi phê duyệt hợp lệ cho đúng mã băm payload này -> trả về idempotent không tạo bản ghi thừa
        existing_app = conn.execute(
            """SELECT * FROM approvals
               WHERE ticket_id = ? AND decision = ? AND approved_payload_sha256 = ? AND is_valid = 1
               LIMIT 1""",
            (ticket_id, req.decision, current_hash),
        ).fetchone()
        if existing_app:
            resp = {
                "message": "Quyết định phê duyệt cho payload hiện tại đã được ghi nhận trước đó (chống trùng lặp).",
                "approval_id": existing_app["approval_id"],
                "decision": req.decision,
                "ticket_state": row["state"],
                "idempotent_replay": True,
            }
            conn.execute(
                "INSERT OR REPLACE INTO idempotency_records VALUES (?, 'APPROVE_TICKET', ?, ?, ?, ?)",
                (req.idempotency_key, ticket_id, current_user["user_id"], json.dumps(resp, ensure_ascii=False), now_iso()),
            )
            conn.commit()
            return resp

        approval_id = f"APR-{uuid.uuid4().hex[:8].upper()}"
        next_state = "PLANNED" if req.decision == "APPROVE" else "REJECTED"
        summary_note = (
            f"Đã được phê duyệt bởi {current_user['full_name']} ({current_user['user_id']}), mã phê duyệt {approval_id}. Sẵn sàng thực thi."
            if req.decision == "APPROVE"
            else f"Bị từ chối phê duyệt bởi {current_user['full_name']} ({current_user['user_id']}): {req.comment or 'Không đạt yêu cầu.'}"
        )

        conn.execute(
            "INSERT INTO approvals VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
            (approval_id, ticket_id, current_user["user_id"], req.decision, current_hash, req.comment, now_iso()),
        )
        conn.execute(
            "UPDATE tickets SET state = ?, payload_sha256 = ?, action_plan_summary = ?, updated_at = ? WHERE ticket_id = ?",
            (next_state, current_hash, summary_note, now_iso(), ticket_id),
        )

        resp = {
            "message": summary_note,
            "approval_id": approval_id,
            "decision": req.decision,
            "approved_payload_sha256": current_hash,
            "ticket_state": next_state,
            "idempotent_replay": False,
        }
        conn.execute(
            "INSERT INTO idempotency_records VALUES (?, 'APPROVE_TICKET', ?, ?, ?, ?)",
            (req.idempotency_key, ticket_id, current_user["user_id"], json.dumps(resp, ensure_ascii=False), now_iso()),
        )
        conn.commit()

        log_agent_trace(
            conn, ticket_id, current_user["user_id"], f"HUMAN_DECISION_{req.decision}",
            row["state"], next_state,
            [{"approval_id": approval_id, "approved_payload_sha256": current_hash}],
            "POL-11,POL-13", approval_id, summary_note, llm_mode, model_name,
        )
        return resp

    # -------------------------------------------------------------------------
    # CONTROLLED EXECUTION WITH IDEMPOTENCY & PAYLOAD HASH VERIFICATION
    # -------------------------------------------------------------------------
    @app.post("/api/tickets/{ticket_id}/execute")
    def execute_ticket_action(
        ticket_id: str,
        req: ExecuteTicketRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        llm_mode, model_name = resolve_effective_llm_mode()
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy ticket.")

        state_before = row["state"]
        try:
            exec_res = tool_execute_controlled_action(
                conn=conn,
                ticket_id=ticket_id,
                actor_user=current_user,
                idempotency_key=req.idempotency_key,
            )
            log_agent_trace(
                conn, ticket_id, current_user["user_id"],
                "EXECUTE_IDEMPOTENT_REPLAY" if exec_res.get("idempotent_replay") else "EXECUTE_ACTION_COMMITTED",
                state_before, "EXECUTED",
                [exec_res],
                "POL-12,POL-13,POL-14", exec_res.get("approval_id"),
                f"Thực thi thành công grant_id={exec_res.get('grant_id')} (replay={exec_res.get('idempotent_replay')})",
                llm_mode, model_name,
            )
            # Kịch bản kiểm thử #5 nhóm Lỗi & Phục hồi: Giả lập rớt mạng/timeout NGAY SAU KHI DB đã commit!
            if req.simulate_timeout_after_commit and not exec_res.get("idempotent_replay"):
                raise HTTPException(
                    status_code=504,
                    detail="SIMULATED_POST_COMMIT_TIMEOUT: Giao dịch đã ghi xuống DB nhưng phản hồi mạng bị đứt quãng (hãy retry với cùng idempotency_key!).",
                )
            updated = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
            return {"execution": exec_res, "ticket": _serialize_ticket(conn, updated)}

        except PermissionError as p_err:
            log_agent_trace(
                conn, ticket_id, current_user["user_id"], "SECURITY_BLOCK_EXECUTION",
                state_before, row["state"], [{"idempotency_key": req.idempotency_key}],
                "POL-11,POL-12,POL-13", None, str(p_err), llm_mode, model_name,
            )
            raise HTTPException(status_code=403, detail=str(p_err))
        except ValueError as v_err:
            raise HTTPException(status_code=400, detail=str(v_err))

    # -------------------------------------------------------------------------
    # PRIORITY SLA MIN-HEAP, TOOL REGISTRY, POLICIES, ASSETS & TRACES
    # -------------------------------------------------------------------------
    @app.get("/api/priority-queue")
    def get_sla_min_heap_queue(
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        if current_user["role"] == "REQUESTER":
            raise HTTPException(status_code=403, detail="Chỉ nhân viên Hỗ trợ (SUPPORT) và Quản lý (APPROVER) mới xem toàn bộ hàng đợi SLA nội bộ.")
        ordered = build_priority_sla_min_heap(conn)
        return {
            "algorithm": "Min-Heap Priority Queue (heapq) — O(N log N) ordering by (priority_rank, sla_deadline_ts, created_at)",
            "open_count": len(ordered),
            "queue": ordered[:50],
        }

    @app.get("/api/tools-registry")
    def get_tools_registry(current_user: Dict[str, Any] = Depends(get_current_user)):
        return {
            "tools": [
                {
                    "name": "tool_find_duplicate_or_related",
                    "type": "READ + ALGORITHM (Hash Map O(1) & Token Jaccard)",
                    "exposed_to_llm_triage": True,
                    "requires_approval": False,
                    "description": "Chuẩn hóa văn bản tạo khóa băm SHA-256 tra cứu O(1) trên Hash Map và so khớp Jaccard >= 0.78 để tự động gom/đóng phiếu trùng.",
                },
                {
                    "name": "tool_search_policies",
                    "type": "READ (SQLite Policy/SOP Store)",
                    "exposed_to_llm_triage": True,
                    "requires_approval": False,
                    "description": "Đọc 14 quy định nội bộ ISO 13485 / ISO 9001, SLA và chính sách bảo mật (POL-01..POL-14).",
                },
                {
                    "name": "tool_lookup_asset_and_grants",
                    "type": "READ (Inventory & Grants DB)",
                    "exposed_to_llm_triage": True,
                    "requires_approval": False,
                    "description": "Tra cứu tồn kho thiết bị Lab (EQ-*), lô Enzyme (ENZ-*), license phần mềm (APP-*), kho NAS (NAS-*) và quyền hiện có của nhân viên.",
                },
                {
                    "name": "tool_evaluate_policy_and_create_draft",
                    "type": "WRITE_DRAFT (Deterministic Backend Policy Gate)",
                    "exposed_to_llm_triage": False,
                    "requires_approval": False,
                    "description": "Áp dụng quy tắc cứng Backend tính Priority/SLA, kiểm tra hạn mức tự động từ chối (POL-03/06/07/09) và khóa mã băm SHA-256 của payload.",
                },
                {
                    "name": "tool_execute_controlled_action",
                    "type": "SIDE_EFFECT_WRITE (Gated by Approval + Payload SHA-256 + Idempotency)",
                    "exposed_to_llm_triage": False,
                    "requires_approval": True,
                    "description": "Trừ tồn kho và cấp quyền thực tế. Bị cô lập hoàn toàn khỏi LLM Triage; kiểm tra cứng bảng approvals, approver_id != requester_id, payload_sha256 và idempotency_key.",
                },
            ]
        }

    @app.get("/api/policies")
    def list_policies(
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        rows = conn.execute("SELECT * FROM policies ORDER BY policy_id").fetchall()
        return {"policies": [dict(r) for r in rows]}

    @app.get("/api/assets")
    def list_assets(
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        rows = conn.execute("SELECT * FROM assets_and_apps ORDER BY asset_id").fetchall()
        return {"assets": [dict(r) for r in rows]}

    @app.get("/api/traces")
    def list_traces(
        limit: int = Query(default=60, ge=1, le=300),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        if current_user["role"] == "REQUESTER":
            rows = conn.execute(
                """SELECT tr.* FROM agent_traces tr
                   LEFT JOIN tickets tk ON tr.ticket_id = tk.ticket_id
                   WHERE tr.actor_id = ? OR tk.requester_id = ?
                   ORDER BY tr.created_at DESC LIMIT ?""",
                (current_user["user_id"], current_user["user_id"], limit),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM agent_traces ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return {"traces": [dict(r) for r in rows]}

    # -------------------------------------------------------------------------
    # R&D PROJECT STAGE-GATE MANAGEMENT (ISO 13485 / ISO 9001 CORE WORKSPACE)
    # -------------------------------------------------------------------------
    GATE_NAMES = {
        0: "Gate 0: Đề xuất Ý tưởng (FM-01)",
        1: "Gate 1: Đề cương & SOP Khảo sát (PR-02)",
        2: "Gate 2: Nghiên cứu & Tối ưu Công thức",
        3: "Gate 3: Thẩm định Hiệu năng (LoD/Độ lặp)",
        4: "Gate 4: Sản xuất Thử nghiệm Pilot (3 Lô)",
        5: "Gate 5: Hồ sơ Thương mại hóa & Lưu hành",
    }

    def _serialize_project(conn: sqlite3.Connection, row: sqlite3.Row, current_user: Dict[str, Any]) -> Dict[str, Any]:
        p = dict(row)
        pid = p["project_id"]
        lead = conn.execute("SELECT full_name, specialty, department FROM users WHERE user_id = ?", (p["lead_user_id"],)).fetchone()
        p["lead_name"] = lead["full_name"] if lead else p["lead_user_id"]
        p["lead_specialty"] = lead["specialty"] if lead else ""
        p["lead_department"] = lead["department"] if lead else ""
        p["current_gate_label"] = GATE_NAMES.get(int(p["current_gate"]), f"Gate {p['current_gate']}")
        st_code = p.get("lifecycle_state") or "IN_PROGRESS"
        lv_code = p.get("project_level") or ("CAI_TIEN_ECR" if p["project_type"] == "ECR_IMPROVEMENT" else "CAP_CONG_TY")
        p["lifecycle_state"] = st_code
        p["lifecycle_state_label"] = LIFECYCLE_LABELS_VI.get(st_code, st_code)
        p["project_level"] = lv_code
        p["project_level_label"] = PROJECT_LEVEL_LABELS_VI.get(lv_code, lv_code)
        p["kpi_targets"] = json.loads(p.get("kpi_targets_json") or "[]")
        p["sops"] = json.loads(p.get("sops_json") or "[]")

        gov_bundle = compute_project_governance_metrics(conn, p)
        p.update(gov_bundle)
        p["allowed_lifecycle_actions"] = get_allowed_actions_for_user(conn, p, current_user)
        rel = get_user_project_relation(conn, p, current_user)
        is_locked = st_code in LOCKED_LIFECYCLE_STATES
        is_review_frozen = st_code in REVIEW_FROZEN_METADATA_STATES
        p["viewer_permissions"] = {
            **rel,
            "is_locked": is_locked,
            "is_review_frozen": is_review_frozen,
            "can_edit_structure": (not is_locked) and (not is_review_frozen) and (
                rel["is_pi"] or rel["is_qlkh_support"] or rel["is_council_approver"]
            ),
            "can_contribute_execution": (not is_locked) and (
                rel["is_member"] or rel["is_qlkh_support"] or rel["is_council_approver"]
            ),
            "can_delete_draft": (st_code == "DRAFT") and (rel["is_pi"] or rel["is_council_approver"]),
        }

        logs = conn.execute(
            """SELECT l.*, u.full_name AS author_name
               FROM rd_experiment_logs l LEFT JOIN users u ON l.author_id = u.user_id
               WHERE l.project_id = ? ORDER BY l.created_at DESC""",
            (pid,),
        ).fetchall()
        p["experiment_logs"] = [dict(x) for x in logs]

        arts = conn.execute(
            """SELECT a.*, u.full_name AS author_name
               FROM rd_project_artifacts a LEFT JOIN users u ON a.author_id = u.user_id
               WHERE a.project_id = ? ORDER BY a.created_at DESC""",
            (pid,),
        ).fetchall()
        p["artifacts"] = [dict(a) for a in arts]

        like_pid = f"%{pid}%"
        grants = conn.execute(
            """SELECT g.*, a.name AS asset_name, a.unit
               FROM user_grants_and_allocations g
               LEFT JOIN assets_and_apps a ON g.target_id = a.asset_id
               WHERE g.details LIKE ?
               ORDER BY g.granted_at DESC""",
            (like_pid,),
        ).fetchall()
        p["allocated_resources"] = [dict(g) for g in grants]

        if current_user["role"] == "REQUESTER":
            t_rows = conn.execute(
                "SELECT * FROM tickets WHERE requester_id = ? AND (title LIKE ? OR description LIKE ?) ORDER BY updated_at DESC",
                (current_user["user_id"], like_pid, like_pid),
            ).fetchall()
        else:
            t_rows = conn.execute(
                "SELECT * FROM tickets WHERE (title LIKE ? OR description LIKE ?) ORDER BY updated_at DESC",
                (like_pid, like_pid),
            ).fetchall()
        p["linked_tickets"] = [_serialize_ticket(conn, tr) for tr in t_rows]
        return p

    @app.get("/api/projects/dashboard")
    def get_research_dashboard(
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        return build_research_dashboard_analytics(conn)

    @app.get("/api/projects/export-csv")
    def download_projects_csv_report(
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        csv_bytes = export_projects_report_csv(conn)
        ts_tag = dt.datetime.now().strftime("%Y%m%d_%H%M")
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="Bao_Cao_Quan_Ly_NCKH_ABT_{ts_tag}.csv"'},
        )

    @app.get("/api/users")
    def list_staff_directory(
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        rows = conn.execute(
            "SELECT user_id, username, full_name, role, department, specialty FROM users ORDER BY user_id"
        ).fetchall()
        return {"users": [dict(r) for r in rows]}

    @app.get("/api/projects")
    def list_rd_projects(
        q: Optional[str] = Query(default=None),
        lifecycle_state: Optional[str] = Query(default=None),
        project_level: Optional[str] = Query(default=None),
        research_year: Optional[int] = Query(default=None),
        lead_user_id: Optional[str] = Query(default=None),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        clauses = []
        params = []
        if lifecycle_state:
            clauses.append("lifecycle_state = ?")
            params.append(lifecycle_state.strip().upper())
        if project_level:
            clauses.append("project_level = ?")
            params.append(project_level.strip().upper())
        if research_year:
            clauses.append("research_year = ?")
            params.append(int(research_year))
        if lead_user_id:
            clauses.append("lead_user_id = ?")
            params.append(lead_user_id.strip().upper())
        if q and q.strip():
            kw = f"%{q.strip()}%"
            clauses.append("(project_id LIKE ? OR title LIKE ? OR product_line LIKE ? OR objective_summary LIKE ?)")
            params.extend([kw, kw, kw, kw])

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(f"SELECT * FROM rd_projects {where_sql} ORDER BY updated_at DESC, project_id ASC", tuple(params)).fetchall()
        return {
            "gate_definitions": GATE_NAMES,
            "stage_gate_blueprints": STAGE_GATE_BLUEPRINTS,
            "lifecycle_labels": LIFECYCLE_LABELS_VI,
            "project_level_labels": PROJECT_LEVEL_LABELS_VI,
            "member_role_labels": MEMBER_ROLE_LABELS_VI,
            "budget_category_labels": BUDGET_CATEGORY_LABELS_VI,
            "output_type_labels": OUTPUT_TYPE_LABELS_VI,
            "projects": [_serialize_project(conn, r, current_user) for r in rows],
        }

    @app.get("/api/projects/{project_id}")
    def get_rd_project_detail(
        project_id: str,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (project_id.strip().upper(),)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {project_id}.")
        return _serialize_project(conn, row, current_user)

    @app.post("/api/projects")
    def create_rd_project(
        req: CreateRDProjectRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        yr = int(req.research_year)
        prefix = f"ECR-{yr}-" if req.project_type == "ECR_IMPROVEMENT" else f"RD-{yr}-"
        pid = next_numeric_id(conn, "rd_projects", "project_id", prefix, pad=3)

        init_gate = 1 if req.project_type == "ECR_IMPROVEMENT" else 0
        lv_val = (
            "CAI_TIEN_ECR"
            if req.project_type == "ECR_IMPROVEMENT" and req.project_level.value == "CAP_CONG_TY"
            else req.project_level.value
        )
        default_sops = req.sops or [
            f"SOP-{pid}-01: Khảo sát thông số cơ sở & độ tương thích vật liệu",
            f"SOP-{pid}-02: Tối ưu công thức & kiểm tra độ lặp lại nội bộ",
            f"SOP-{pid}-03: Thẩm định hiệu năng & độ ổn định theo ISO 13485",
        ]
        kpis = [k.strip() for k in (req.kpi_targets or []) if k.strip()] or [
            "Đạt chỉ tiêu độ lặp lại CV <= 3%",
            "Đạt độ ổn định tăng tốc 37°C",
        ]
        ts = now_iso()
        conn.execute(
            """INSERT INTO rd_projects VALUES (
                ?, ?, ?, ?, ?, ?, 'DRAFT', ?, ?, 'ACTIVE', ?, ?, ?, ?, ?, ?, NULL, ?, '', ?, ?
            )""",
            (
                pid,
                req.title.strip(),
                req.product_line.strip(),
                req.project_type,
                lv_val,
                yr,
                current_user["user_id"],
                init_gate,
                req.objective_summary.strip(),
                json.dumps(kpis, ensure_ascii=False),
                json.dumps(default_sops, ensure_ascii=False),
                req.nas_folder_id.strip().upper(),
                req.start_date,
                req.end_date,
                round(float(req.approved_budget_vnd), 2),
                ts,
                ts,
            ),
        )

        # Tự động liên kết Chủ nhiệm đề tài (100% đóng góp ban đầu), mốc tiến độ khởi tạo & dòng dự toán gốc
        mem_id = next_numeric_id(conn, "rd_project_members", "member_record_id", "MEM-", pad=4)
        conn.execute(
            "INSERT INTO rd_project_members VALUES (?, ?, ?, 'CHU_NHIEM', ?, 100.0, ?)",
            (mem_id, pid, current_user["user_id"], "Chủ nhiệm đề tài — Phụ trách thuyết minh, điều phối thực nghiệm & nghiệm thu", ts),
        )
        ms_id = next_numeric_id(conn, "rd_project_milestones", "milestone_id", "MS-", pad=4)
        conn.execute(
            "INSERT INTO rd_project_milestones VALUES (?, ?, ?, ?, ?, 'PENDING', 0, '', ?)",
            (ms_id, pid, "Hoàn thành thuyết minh đề cương & khảo sát thực nghiệm giai đoạn đầu", max(1, init_gate), req.end_date, ts),
        )
        if float(req.approved_budget_vnd) > 0:
            bdg_id = next_numeric_id(conn, "rd_budget_items", "budget_id", "BDG-", pad=4)
            conn.execute(
                "INSERT INTO rd_budget_items VALUES (?, ?, 'HOA_CHAT_VAT_TU', ?, ?, 0.0, ?)",
                (bdg_id, pid, "Dự toán hóa chất, enzyme và vật tư tiêu hao thực nghiệm", round(float(req.approved_budget_vnd), 2), ts),
            )
        hist_id = next_numeric_id(conn, "rd_lifecycle_history", "history_id", "LCH-", pad=4)
        conn.execute(
            "INSERT INTO rd_lifecycle_history VALUES (?, ?, ?, 'NEW', 'DRAFT', 'Khởi tạo hồ sơ nháp đề tài NCKH.', ?)",
            (hist_id, pid, current_user["user_id"], ts),
        )
        conn.commit()
        new_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã khởi tạo hồ sơ đề tài {pid} ở trạng thái Nháp (DRAFT) thành công!",
            "project": _serialize_project(conn, new_row, current_user),
        }

    @app.put("/api/projects/{project_id}")
    def update_rd_project(
        project_id: str,
        req: UpdateRDProjectRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        try:
            assert_can_manage_structure(conn, p_dict, current_user, "cập nhật thông tin đề tài")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        ext_d = (p_dict.get("extended_end_date") or "").strip()
        if ext_d and dt.date.fromisoformat(ext_d) < dt.date.fromisoformat(req.end_date):
            raise HTTPException(status_code=400, detail="Ngày kết thúc gốc không được vượt quá Ngày gia hạn hiện có.")
        eff_end = ext_d if ext_d else req.end_date
        ms_rows = conn.execute("SELECT title, due_date FROM rd_project_milestones WHERE project_id = ?", (pid,)).fetchall()
        for ms in ms_rows:
            if ms["due_date"] < req.start_date or ms["due_date"] > eff_end:
                raise HTTPException(
                    status_code=400,
                    detail=f"Không thể thu hẹp thời gian đề tài vì mốc tiến độ '{ms['title']}' ({ms['due_date']}) sẽ nằm ngoài khoảng [{req.start_date} .. {eff_end}]!",
                )

        sums = conn.execute(
            "SELECT COALESCE(SUM(allocated_vnd), 0) AS alloc, COALESCE(SUM(spent_vnd), 0) AS spent FROM rd_budget_items WHERE project_id = ?",
            (pid,),
        ).fetchone()
        if float(req.approved_budget_vnd) + 0.01 < float(sums["spent"]):
            raise HTTPException(
                status_code=400,
                detail=f"Dự toán đề tài ({req.approved_budget_vnd:,.0f} VNĐ) không được nhỏ hơn tổng kinh phí đã giải ngân thực tế ({sums['spent']:,.0f} VNĐ)!",
            )

        kpis = [k.strip() for k in (req.kpi_targets or []) if k.strip()] or json.loads(p_dict.get("kpi_targets_json") or "[]")
        sops = [s.strip() for s in (req.sops or []) if s.strip()] or json.loads(p_dict.get("sops_json") or "[]")
        lv_val = req.project_level.value if req.project_level else p_dict.get("project_level", "CAP_CONG_TY")
        yr_val = int(req.research_year) if req.research_year else int(p_dict.get("research_year", 2026))
        ts = now_iso()

        conn.execute(
            """UPDATE rd_projects
               SET title = ?, product_line = ?, project_level = ?, research_year = ?,
                   objective_summary = ?, kpi_targets_json = ?, sops_json = ?, nas_folder_id = ?,
                   start_date = ?, end_date = ?, approved_budget_vnd = ?, updated_at = ?
               WHERE project_id = ?""",
            (
                req.title.strip(),
                req.product_line.strip(),
                lv_val,
                yr_val,
                req.objective_summary.strip(),
                json.dumps(kpis, ensure_ascii=False),
                json.dumps(sops, ensure_ascii=False),
                req.nas_folder_id.strip().upper(),
                req.start_date,
                req.end_date,
                round(float(req.approved_budget_vnd), 2),
                ts,
                pid,
            ),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": f"Đã cập nhật thông tin đề tài {pid} thành công!", "project": _serialize_project(conn, updated, current_user)}

    @app.delete("/api/projects/{project_id}")
    def delete_draft_rd_project(
        project_id: str,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        if p_dict.get("lifecycle_state") != "DRAFT":
            raise HTTPException(
                status_code=400,
                detail=f"Chỉ được phép xóa đề tài đang ở trạng thái Nháp (DRAFT). Đề tài {pid} hiện ở trạng thái '{p_dict.get('lifecycle_state')}'!",
            )
        rel = get_user_project_relation(conn, p_dict, current_user)
        if not (rel["is_pi"] or rel["is_council_approver"]):
            raise HTTPException(status_code=403, detail="CHẶN PHÂN QUYỀN (RBAC): Chỉ Chủ nhiệm đề tài hoặc Trưởng phòng R&D mới được xóa bản nháp đề tài.")

        for child_tbl in (
            "rd_project_members",
            "rd_project_milestones",
            "rd_budget_items",
            "rd_scientific_outputs",
            "rd_lifecycle_history",
            "rd_experiment_logs",
            "rd_project_artifacts",
            "rd_coauthor_sessions",
        ):
            conn.execute(f"DELETE FROM {child_tbl} WHERE project_id = ?", (pid,))
        conn.execute("DELETE FROM rd_projects WHERE project_id = ?", (pid,))
        conn.commit()
        return {"message": f"Đã xóa hoàn toàn hồ sơ nháp {pid}.", "deleted_project_id": pid}

    @app.post("/api/projects/{project_id}/lifecycle")
    def transition_project_lifecycle(
        project_id: str,
        req: ProjectLifecycleTransitionRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        try:
            res = execute_lifecycle_transition(
                conn=conn,
                project_row=dict(p_row),
                actor=current_user,
                target_state=req.target_state.value,
                comment=req.comment,
                extended_end_date=req.extended_end_date,
            )
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã chuyển trạng thái đề tài {pid} sang '{res['to_state_label']}' ({res['to_state']})!",
            "transition": res,
            "project": _serialize_project(conn, updated, current_user),
        }

    # -------------------------------------------------------------------------
    # 4-WAY RELATIONAL CRUD: MEMBERS, MILESTONES, BUDGET ITEMS & SCIENTIFIC OUTPUTS
    # -------------------------------------------------------------------------
    @app.post("/api/projects/{project_id}/members")
    def add_or_update_project_member(
        project_id: str,
        req: UpsertProjectMemberRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        try:
            assert_can_manage_structure(conn, p_dict, current_user, "quản lý nhân sự tham gia đề tài")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        target_uid = req.user_id.strip().upper()
        u_exists = conn.execute("SELECT full_name FROM users WHERE user_id = ?", (target_uid,)).fetchone()
        if not u_exists:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy mã nhân sự {target_uid} trong danh bạ.")
        if target_uid == p_dict["lead_user_id"] and req.member_role != "CHU_NHIEM":
            raise HTTPException(status_code=400, detail="Nhân sự là Chủ nhiệm đề tài chính phải giữ vai trò 'CHU_NHIEM'.")
        if target_uid != p_dict["lead_user_id"] and req.member_role == "CHU_NHIEM":
            raise HTTPException(status_code=400, detail=f"Đề tài đã có Chủ nhiệm là {p_dict['lead_user_id']}, vui lòng chọn vai trò thành viên khác.")

        other_sum = conn.execute(
            "SELECT COALESCE(SUM(contribution_pct), 0) FROM rd_project_members WHERE project_id = ? AND user_id != ?",
            (pid, target_uid),
        ).fetchone()[0]
        new_total = round(float(other_sum) + float(req.contribution_pct), 2)
        if new_total > 100.01:
            raise HTTPException(
                status_code=400,
                detail=f"Ràng buộc nhân sự: Tổng tỷ lệ đóng góp vượt quá 100% ({new_total}%). Phần còn lại tối đa có thể phân bổ là {round(100.0 - float(other_sum), 2)}%!",
            )

        existing = conn.execute(
            "SELECT member_record_id FROM rd_project_members WHERE project_id = ? AND user_id = ?",
            (pid, target_uid),
        ).fetchone()
        ts = now_iso()
        if existing:
            conn.execute(
                "UPDATE rd_project_members SET member_role = ?, task_assignment = ?, contribution_pct = ? WHERE member_record_id = ?",
                (req.member_role, req.task_assignment.strip(), round(float(req.contribution_pct), 2), existing["member_record_id"]),
            )
            action_verb = "cập nhật"
        else:
            mem_id = next_numeric_id(conn, "rd_project_members", "member_record_id", "MEM-", pad=4)
            conn.execute(
                "INSERT INTO rd_project_members VALUES (?, ?, ?, ?, ?, ?, ?)",
                (mem_id, pid, target_uid, req.member_role, req.task_assignment.strip(), round(float(req.contribution_pct), 2), ts),
            )
            action_verb = "thêm"

        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã {action_verb} thành viên {u_exists['full_name']} ({req.contribution_pct}%) — Tổng đóng góp hiện tại: {new_total}%.",
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.delete("/api/projects/{project_id}/members/{member_record_id}")
    def remove_project_member(
        project_id: str,
        member_record_id: str,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        try:
            assert_can_manage_structure(conn, p_dict, current_user, "xóa thành viên đề tài")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        m_row = conn.execute(
            "SELECT * FROM rd_project_members WHERE member_record_id = ? AND project_id = ?",
            (member_record_id.strip().upper(), pid),
        ).fetchone()
        if not m_row:
            raise HTTPException(status_code=404, detail="Không tìm thấy bản ghi thành viên.")
        if m_row["user_id"] == p_dict["lead_user_id"]:
            raise HTTPException(status_code=400, detail="Không thể xóa Chủ nhiệm đề tài khỏi danh sách thực hiện!")

        conn.execute("DELETE FROM rd_project_members WHERE member_record_id = ?", (m_row["member_record_id"],))
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (now_iso(), pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": "Đã xóa thành viên khỏi đề tài.", "project": _serialize_project(conn, updated, current_user)}

    @app.post("/api/projects/{project_id}/milestones")
    def create_project_milestone(
        project_id: str,
        req: UpsertProjectMilestoneRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        try:
            assert_can_contribute_execution(conn, p_dict, current_user, "thêm mốc tiến độ đề tài")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        eff_end = get_effective_end_date(p_dict)
        if req.due_date < p_dict["start_date"] or req.due_date > eff_end:
            raise HTTPException(
                status_code=400,
                detail=f"Ràng buộc thời gian không hợp lệ: Hạn mốc tiến độ ({req.due_date}) phải nằm trong thời hạn thực hiện đề tài [{p_dict['start_date']} .. {eff_end}]!",
            )

        prog = 100 if req.status == "COMPLETED" else int(req.progress_pct)
        status_val = "COMPLETED" if prog == 100 else ("IN_PROGRESS" if prog > 0 and req.status == "PENDING" else req.status)
        ms_id = next_numeric_id(conn, "rd_project_milestones", "milestone_id", "MS-", pad=4)
        ts = now_iso()
        conn.execute(
            "INSERT INTO rd_project_milestones VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ms_id, pid, req.title.strip(), int(req.gate_number), req.due_date, status_val, prog, req.report_note.strip(), ts),
        )
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": f"Đã thêm mốc tiến độ {ms_id}!", "project": _serialize_project(conn, updated, current_user)}

    @app.put("/api/projects/{project_id}/milestones/{milestone_id}")
    def update_project_milestone(
        project_id: str,
        milestone_id: str,
        req: UpsertProjectMilestoneRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        try:
            assert_can_contribute_execution(conn, p_dict, current_user, "cập nhật tiến độ mốc nghiên cứu")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        ms_row = conn.execute(
            "SELECT * FROM rd_project_milestones WHERE milestone_id = ? AND project_id = ?",
            (milestone_id.strip().upper(), pid),
        ).fetchone()
        if not ms_row:
            raise HTTPException(status_code=404, detail="Không tìm thấy mốc tiến độ.")

        eff_end = get_effective_end_date(p_dict)
        if req.due_date < p_dict["start_date"] or req.due_date > eff_end:
            raise HTTPException(
                status_code=400,
                detail=f"Ràng buộc thời gian không hợp lệ: Hạn mốc tiến độ ({req.due_date}) phải nằm trong [{p_dict['start_date']} .. {eff_end}]!",
            )

        prog = 100 if req.status == "COMPLETED" else int(req.progress_pct)
        status_val = "COMPLETED" if prog == 100 else ("IN_PROGRESS" if prog > 0 and req.status == "PENDING" else req.status)
        ts = now_iso()
        conn.execute(
            """UPDATE rd_project_milestones
               SET title = ?, gate_number = ?, due_date = ?, status = ?, progress_pct = ?, report_note = ?, updated_at = ?
               WHERE milestone_id = ?""",
            (req.title.strip(), int(req.gate_number), req.due_date, status_val, prog, req.report_note.strip(), ts, ms_row["milestone_id"]),
        )
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": f"Đã cập nhật mốc tiến độ {ms_row['milestone_id']} ({prog}%)!", "project": _serialize_project(conn, updated, current_user)}

    @app.delete("/api/projects/{project_id}/milestones/{milestone_id}")
    def delete_project_milestone(
        project_id: str,
        milestone_id: str,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        try:
            assert_can_manage_structure(conn, dict(p_row), current_user, "xóa mốc tiến độ")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        cur = conn.execute(
            "DELETE FROM rd_project_milestones WHERE milestone_id = ? AND project_id = ?",
            (milestone_id.strip().upper(), pid),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy mốc tiến độ cần xóa.")
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (now_iso(), pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": "Đã xóa mốc tiến độ.", "project": _serialize_project(conn, updated, current_user)}

    @app.post("/api/projects/{project_id}/budget-items")
    def create_project_budget_item(
        project_id: str,
        req: UpsertBudgetItemRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        try:
            assert_can_manage_structure(conn, p_dict, current_user, "thêm hạng mục dự toán kinh phí")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        approved_cap = float(p_dict.get("approved_budget_vnd") or 0.0)
        sums = conn.execute(
            "SELECT COALESCE(SUM(allocated_vnd), 0) AS alloc, COALESCE(SUM(spent_vnd), 0) AS spent FROM rd_budget_items WHERE project_id = ?",
            (pid,),
        ).fetchone()
        new_alloc = float(sums["alloc"]) + float(req.allocated_vnd)
        new_spent = float(sums["spent"]) + float(req.spent_vnd)
        if new_alloc > approved_cap + 1.0:
            raise HTTPException(
                status_code=400,
                detail=f"Ràng buộc kinh phí: Tổng dự toán phân bổ ({new_alloc:,.0f} VNĐ) vượt quá Tổng dự toán đề tài ({approved_cap:,.0f} VNĐ)!",
            )
        if new_spent > approved_cap + 1.0:
            raise HTTPException(
                status_code=400,
                detail=f"CHẶN VƯỢT TRẦN KINH PHÍ: Tổng chi tiêu giải ngân thực tế ({new_spent:,.0f} VNĐ) vượt quá Dự toán được duyệt ({approved_cap:,.0f} VNĐ)!",
            )

        bdg_id = next_numeric_id(conn, "rd_budget_items", "budget_id", "BDG-", pad=4)
        ts = now_iso()
        conn.execute(
            "INSERT INTO rd_budget_items VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bdg_id, pid, req.category, req.description.strip(), round(float(req.allocated_vnd), 2), round(float(req.spent_vnd), 2), ts),
        )
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": f"Đã thêm hạng mục kinh phí {bdg_id}!", "project": _serialize_project(conn, updated, current_user)}

    @app.put("/api/projects/{project_id}/budget-items/{budget_id}")
    def update_project_budget_item(
        project_id: str,
        budget_id: str,
        req: UpsertBudgetItemRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        b_row = conn.execute(
            "SELECT * FROM rd_budget_items WHERE budget_id = ? AND project_id = ?",
            (budget_id.strip().upper(), pid),
        ).fetchone()
        if not b_row:
            raise HTTPException(status_code=404, detail="Không tìm thấy hạng mục kinh phí.")

        try:
            if abs(float(req.allocated_vnd) - float(b_row["allocated_vnd"])) > 0.01:
                assert_can_manage_structure(conn, p_dict, current_user, "điều chỉnh phân bổ dự toán")
            else:
                assert_can_contribute_execution(conn, p_dict, current_user, "cập nhật chi tiêu giải ngân")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        approved_cap = float(p_dict.get("approved_budget_vnd") or 0.0)
        sums = conn.execute(
            "SELECT COALESCE(SUM(allocated_vnd), 0) AS alloc, COALESCE(SUM(spent_vnd), 0) AS spent FROM rd_budget_items WHERE project_id = ? AND budget_id != ?",
            (pid, b_row["budget_id"]),
        ).fetchone()
        new_alloc = float(sums["alloc"]) + float(req.allocated_vnd)
        new_spent = float(sums["spent"]) + float(req.spent_vnd)
        if new_alloc > approved_cap + 1.0:
            raise HTTPException(
                status_code=400,
                detail=f"Ràng buộc kinh phí: Tổng dự toán phân bổ ({new_alloc:,.0f} VNĐ) vượt quá Tổng dự toán đề tài ({approved_cap:,.0f} VNĐ)!",
            )
        if new_spent > approved_cap + 1.0:
            raise HTTPException(
                status_code=400,
                detail=f"CHẶN VƯỢT TRẦN KINH PHÍ: Tổng giải ngân thực tế ({new_spent:,.0f} VNĐ) không được vượt Dự toán được duyệt ({approved_cap:,.0f} VNĐ)!",
            )

        ts = now_iso()
        conn.execute(
            """UPDATE rd_budget_items
               SET category = ?, description = ?, allocated_vnd = ?, spent_vnd = ?, updated_at = ?
               WHERE budget_id = ?""",
            (req.category, req.description.strip(), round(float(req.allocated_vnd), 2), round(float(req.spent_vnd), 2), ts, b_row["budget_id"]),
        )
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        warn_suffix = " (⚠️ Cảnh báo: Tổng giải ngân đã vượt ngưỡng 85% dự toán!)" if (approved_cap > 0 and new_spent / approved_cap >= 0.85) else ""
        return {
            "message": f"Đã cập nhật hạng mục kinh phí {b_row['budget_id']}{warn_suffix}",
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.delete("/api/projects/{project_id}/budget-items/{budget_id}")
    def delete_project_budget_item(
        project_id: str,
        budget_id: str,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        try:
            assert_can_manage_structure(conn, dict(p_row), current_user, "xóa hạng mục dự toán")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        cur = conn.execute(
            "DELETE FROM rd_budget_items WHERE budget_id = ? AND project_id = ?",
            (budget_id.strip().upper(), pid),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy hạng mục kinh phí.")
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (now_iso(), pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": "Đã xóa hạng mục dự toán.", "project": _serialize_project(conn, updated, current_user)}

    @app.post("/api/projects/{project_id}/outputs")
    def add_scientific_output(
        project_id: str,
        req: CreateScientificOutputRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        try:
            assert_can_contribute_execution(conn, p_dict, current_user, "khai báo sản phẩm khoa học / báo cáo nghiệm thu")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        if req.published_date < p_dict["start_date"]:
            raise HTTPException(
                status_code=400,
                detail=f"Ngày công bố / ban hành sản phẩm ({req.published_date}) không được trước Ngày bắt đầu đề tài ({p_dict['start_date']})!",
            )

        out_id = next_numeric_id(conn, "rd_scientific_outputs", "output_id", "OUT-", pad=4)
        ts = now_iso()
        conn.execute(
            "INSERT INTO rd_scientific_outputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                out_id,
                pid,
                req.output_type,
                req.title.strip(),
                req.journal_or_code.strip(),
                req.published_date,
                req.evidence_ref.strip() or f"NAS://{pid}/Outputs/{out_id}",
                current_user["user_id"],
                ts,
            ),
        )
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": f"Đã ghi nhận sản phẩm khoa học {out_id}!", "project": _serialize_project(conn, updated, current_user)}

    @app.post("/api/projects/{project_id}/outputs/upload")
    async def upload_scientific_output_with_file(
        project_id: str,
        output_type: str = Form(default="BAO_CAO_NGHIEM_THU"),
        title: str = Form(...),
        journal_or_code: str = Form(...),
        published_date: str = Form(...),
        evidence_file: Optional[UploadFile] = File(default=None),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        p_dict = dict(p_row)
        try:
            assert_can_contribute_execution(conn, p_dict, current_user, "tải lên sản phẩm khoa học & minh chứng nghiệm thu")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        try:
            validated = CreateScientificOutputRequest(
                output_type=output_type,
                title=title,
                journal_or_code=journal_or_code,
                published_date=published_date,
                evidence_ref="",
            )
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc))

        if validated.published_date < p_dict["start_date"]:
            raise HTTPException(
                status_code=400,
                detail=f"Ngày ban hành sản phẩm ({validated.published_date}) không được trước Ngày bắt đầu đề tài ({p_dict['start_date']})!",
            )

        saved_ref = f"NAS://{pid}/Outputs/{validated.journal_or_code}"
        ts = now_iso()
        if evidence_file and evidence_file.filename:
            raw_bytes = await evidence_file.read()
            if len(raw_bytes) > 15 * 1024 * 1024:
                raise HTTPException(status_code=400, detail="Tệp minh chứng vượt quá dung lượng tối đa 15 MB.")
            clean_base = re.sub(r"[^A-Za-z0-9._-]", "_", Path(evidence_file.filename).name)
            saved_fname = f"OUTPUT_{pid}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{clean_base}"
            dest = get_artifacts_root() / saved_fname
            dest.write_bytes(raw_bytes)
            saved_ref = f"/api/artifacts/{saved_fname}"
            conn.execute(
                "INSERT INTO rd_project_artifacts VALUES (?, ?, ?, 'SCIENTIFIC_OUTPUT_FILE', ?, ?, ?, ?, ?)",
                (
                    f"ART-{uuid.uuid4().hex[:8].upper()}",
                    pid,
                    int(p_dict["current_gate"]),
                    f"Minh chứng Sản phẩm KH&CN: {validated.title}",
                    saved_fname,
                    validated.journal_or_code,
                    current_user["user_id"],
                    ts,
                ),
            )

        out_id = next_numeric_id(conn, "rd_scientific_outputs", "output_id", "OUT-", pad=4)
        conn.execute(
            "INSERT INTO rd_scientific_outputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                out_id,
                pid,
                validated.output_type,
                validated.title,
                validated.journal_or_code,
                validated.published_date,
                saved_ref,
                current_user["user_id"],
                ts,
            ),
        )
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã tải lên sản phẩm khoa học & minh chứng {out_id} thành công!",
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.delete("/api/projects/{project_id}/outputs/{output_id}")
    def delete_scientific_output(
        project_id: str,
        output_id: str,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đề tài {pid}.")
        try:
            assert_can_manage_structure(conn, dict(p_row), current_user, "xóa sản phẩm khoa học")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        cur = conn.execute(
            "DELETE FROM rd_scientific_outputs WHERE output_id = ? AND project_id = ?",
            (output_id.strip().upper(), pid),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy sản phẩm khoa học.")
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (now_iso(), pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": "Đã xóa bản ghi sản phẩm khoa học.", "project": _serialize_project(conn, updated, current_user)}

    @app.post("/api/projects/{project_id}/logs")
    def add_project_experiment_log(
        project_id: str,
        req: CreateExperimentLogRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        try:
            assert_can_contribute_execution(conn, dict(p_row), current_user, "ghi nhật ký thực nghiệm")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        log_id = next_numeric_id(conn, "rd_experiment_logs", "log_id", "LOG-", pad=4)

        ts = now_iso()
        conn.execute(
            "INSERT INTO rd_experiment_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                log_id,
                pid,
                current_user["user_id"],
                int(p_row["current_gate"]),
                req.sop_code.strip(),
                req.batch_title.strip(),
                req.result_summary.strip(),
                req.measured_metrics.strip(),
                req.evidence_file_ref.strip(),
                ts,
            ),
        )
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã ghi nhận nhật ký thực nghiệm {log_id} vào dự án {pid}!",
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.post("/api/projects/{project_id}/request-gate-advance")
    def request_project_gate_advance(
        project_id: str,
        req: RequestGateAdvanceRequest,
        x_llm_mode: Optional[str] = Header(default=None),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        """
        Kết nối trực tiếp Quản lý Dự án R&D với Luồng Agent Phê duyệt Đề 03:
        Tạo phiếu yêu cầu Mở khóa Cổng tiếp theo (`GATE-RELEASE-APPROVAL` theo POL-10),
        nhờ Trợ lý AI Claude thẩm tra sơ bộ hồ sơ thực nghiệm và trình Trưởng phòng R&D (NV-ABT-01) phê duyệt!
        """
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        try:
            assert_can_contribute_execution(conn, dict(p_row), current_user, "trình mở khóa cổng Stage-Gate")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        cur_g = int(p_row["current_gate"])
        if cur_g >= 5:
            raise HTTPException(status_code=400, detail="Dự án đã hoàn tất Gate 5 (Thương mại hóa).")

        next_g = cur_g + 1
        title = f"[Mở Cổng Dự án {pid}] Trình duyệt chuyển từ Gate {cur_g} sang Gate {next_g}"
        desc = (
            f"Đề nghị phê duyệt mở khóa cổng giai đoạn GATE-RELEASE-APPROVAL cho đề tài {pid} ({p_row['title']}) "
            f"từ Gate {cur_g} sang Gate {next_g}. Kết quả đạt được & chỉ tiêu định lượng: {req.achievement_summary.strip()}"
        )

        ticket_id = next_numeric_id(conn, "tickets", "ticket_id", "TCK-", pad=4)
        ts = now_iso()
        fp = normalize_ticket_fingerprint(current_user["user_id"], title, desc)

        conn.execute(
            """INSERT INTO tickets (
                ticket_id, requester_id, assigned_support_id, title, description,
                state, fingerprint_hash, created_at, updated_at
            ) VALUES (?, ?, 'NV-ABT-03', ?, ?, 'NEW', ?, ?, ?)""",
            (ticket_id, current_user["user_id"], title, desc, fp, ts, ts),
        )
        conn.execute("UPDATE rd_projects SET gate_status = 'WAITING_GATE_APPROVAL', updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()

        engine = ABTRDAgentEngine(mode_override=x_llm_mode)
        triage_result = engine.process_ticket_triage(conn=conn, ticket_id=ticket_id, actor_id=current_user["user_id"])
        t_updated = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        p_updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã gửi hồ sơ trình mở Gate {next_g} cho dự án {pid}! Trợ lý AI đã thẩm tra và chuyển tới bàn Trưởng phòng R&D chờ ký duyệt.",
            "triage_result": triage_result,
            "ticket": _serialize_ticket(conn, t_updated),
            "project": _serialize_project(conn, p_updated, current_user),
        }

    # -------------------------------------------------------------------------
    # R&D AI RESEARCH WORKBENCH (REPLACING DESKTOP IDE / CLAUDE DESKTOP VIA SERVER API KEY)
    # -------------------------------------------------------------------------
    @app.get("/api/templates/fm01.xlsx")
    def download_fm01_template():
        xlsx_bytes = create_fm01_template_bytes()
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="FM-01_De_Xuat_Nghien_Cuu_Mau_ABT.xlsx"'},
        )

    @app.get("/api/artifacts/{filename}")
    def serve_project_artifact(filename: str):
        safe_name = Path(filename).name
        fpath = get_artifacts_root() / safe_name
        if not fpath.exists():
            raise HTTPException(status_code=404, detail="Không tìm thấy tệp hồ sơ nghiên cứu.")
        return FileResponse(str(fpath), filename=safe_name)

    @app.post("/api/projects/upload-fm01")
    async def create_project_from_fm01_excel(
        fm01_file: UploadFile = File(...),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        raw = await fm01_file.read()
        try:
            parsed = parse_uploaded_fm01_xlsx(raw)
            req_obj = CreateRDProjectRequest(**parsed)
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        return create_rd_project(req_obj, current_user=current_user, conn=conn)

    @app.post("/api/projects/{project_id}/ai-gate0-feasibility")
    def ai_generate_gate0_feasibility(
        project_id: str,
        req: GenerateProtocolRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        proj_dict = _serialize_project(conn, p_row, current_user)
        out_path, body_txt, meta = generate_gate0_feasibility_docx(
            project=proj_dict, notes=req.focus_notes, author_name=current_user["full_name"], out_dir=get_artifacts_root()
        )
        ts = now_iso()
        conn.execute(
            "INSERT INTO rd_project_artifacts VALUES (?, ?, 0, 'FEASIBILITY_FM01B_DOCX', ?, ?, ?, ?, ?)",
            (f"ART-{uuid.uuid4().hex[:8].upper()}", pid, f"[Gate 0] Thẩm định Tính khả thi ({out_path.name})", out_path.name, body_txt[:1500], current_user["user_id"], ts),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã xuất Báo cáo Thẩm định Khả thi Gate 0 ({out_path.name})!",
            "download_url": f"/api/artifacts/{out_path.name}",
            "filename": out_path.name,
            "preview_markdown": body_txt,
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.post("/api/projects/{project_id}/ai-generate-protocol")
    def ai_generate_project_protocol(
        project_id: str,
        req: GenerateProtocolRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        if int(p_row["current_gate"]) < 1:
            raise HTTPException(status_code=400, detail="Cổng Gate 1 đang khóa! Dự án hiện ở Gate 0 — vui lòng trình Trưởng phòng phê duyệt mở khóa sang Gate 1 trước.")
        proj_dict = _serialize_project(conn, p_row, current_user)

        out_path, preview_md, sop_list, meta = generate_deep_protocol_pr02(
            project=proj_dict,
            focus_notes=req.focus_notes,
            author_name=current_user["full_name"],
            out_dir=get_artifacts_root(),
        )
        ts = now_iso()
        art_id = f"ART-{uuid.uuid4().hex[:8].upper()}"
        conn.execute(
            "INSERT INTO rd_project_artifacts VALUES (?, ?, 1, 'PROTOCOL_PR02_DOCX', ?, ?, ?, ?, ?)",
            (art_id, pid, f"[Gate 1] Đề cương Chuyên sâu & Bộ SOP ({out_path.name})", out_path.name, preview_md[:1500], current_user["user_id"], ts),
        )
        if sop_list:
            conn.execute("UPDATE rd_projects SET sops_json = ?, updated_at = ? WHERE project_id = ?", (json.dumps(sop_list, ensure_ascii=False), ts, pid))
        conn.commit()

        log_agent_trace(
            conn, None, current_user["user_id"], "RD_COPILOT_PROTOCOL_PR02_GENERATED",
            f"Gate {p_row['current_gate']}", f"Gate {p_row['current_gate']}",
            [{"project_id": pid, "file": out_path.name}], "ISO_13485_DESIGN_PLANNING", None,
            f"Đã soạn đề cương chuyên sâu PR-02 & {len(sop_list)} SOP cho {pid}",
            meta["llm_mode"], meta["model_name"], 0.0, meta["input_tokens"], meta["output_tokens"], 0.0,
        )
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Trợ lý AI Claude đã soạn xong Đề cương chuyên sâu & {len(sop_list)} SOP cho {pid} (file Word sẵn sàng tải về)!",
            "download_url": f"/api/artifacts/{out_path.name}",
            "filename": out_path.name,
            "preview_markdown": preview_md,
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.post("/api/projects/{project_id}/ai-generate-doe")
    def ai_generate_doe_lab_sheet(
        project_id: str,
        req: GenerateDoeWorksheetRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        proj_dict = _serialize_project(conn, p_row, current_user)

        out_path, summary_txt, meta = generate_doe_worksheet_xlsx(
            project=proj_dict,
            experiment_goal=req.experiment_goal,
            author_name=current_user["full_name"],
            out_dir=get_artifacts_root(),
        )
        ts = now_iso()
        art_id = f"ART-{uuid.uuid4().hex[:8].upper()}"
        conn.execute(
            "INSERT INTO rd_project_artifacts VALUES (?, ?, 2, 'DOE_WORKSHEET_XLSX', ?, ?, ?, ?, ?)",
            (art_id, pid, f"[Gate 2] Biểu mẫu Bố trí Thí nghiệm DoE ({out_path.name})", out_path.name, summary_txt, current_user["user_id"], ts),
        )
        conn.commit()

        log_agent_trace(
            conn, None, current_user["user_id"], "RD_COPILOT_DOE_XLSX_GENERATED",
            f"Gate {p_row['current_gate']}", f"Gate {p_row['current_gate']}",
            [{"project_id": pid, "file": out_path.name}], "ISO_13485_DESIGN_INPUT", None,
            summary_txt[:300], meta["llm_mode"], meta["model_name"], 0.0, meta["input_tokens"], meta["output_tokens"], 0.0,
        )
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã sinh Biểu mẫu Ghi chép Phòng Lab {out_path.name} — bạn có thể tải về máy mang vào phòng thí nghiệm!",
            "download_url": f"/api/artifacts/{out_path.name}",
            "filename": out_path.name,
            "summary": summary_txt,
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.post("/api/projects/{project_id}/upload-lab-results")
    async def upload_and_analyze_lab_results(
        project_id: str,
        sop_code: str = Form(default="SOP-RD-01"),
        batch_title: str = Form(...),
        researcher_notes: str = Form(default=""),
        gate_override: Optional[int] = Form(default=None),
        data_file: Optional[UploadFile] = File(default=None),
        result_image: Optional[UploadFile] = File(default=None),
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        try:
            assert_can_contribute_execution(conn, dict(p_row), current_user, "tải lên số liệu thực nghiệm")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        cur_g = int(p_row["current_gate"])
        gate_no = int(gate_override) if gate_override is not None else cur_g
        if gate_no > cur_g:
            raise HTTPException(status_code=400, detail=f"Cổng Gate {gate_no} chưa được mở khóa (dự án đang ở Gate {cur_g})!")
        proj_dict = _serialize_project(conn, p_row, current_user)

        d_bytes = await data_file.read() if (data_file and data_file.filename) else None
        d_name = data_file.filename if (data_file and data_file.filename) else None
        i_bytes = await result_image.read() if (result_image and result_image.filename) else None
        i_name = result_image.filename if (result_image and result_image.filename) else None

        res = analyze_lab_data_and_image(
            project=proj_dict,
            sop_code=sop_code,
            batch_title=batch_title,
            researcher_notes=researcher_notes,
            data_bytes=d_bytes,
            data_filename=d_name,
            image_bytes=i_bytes,
            image_filename=i_name,
            out_dir=get_artifacts_root(),
        )
        ts = now_iso()

        evidence_refs = []
        if res["saved_data_file"]:
            evidence_refs.append(res["saved_data_file"])
            conn.execute(
                "INSERT INTO rd_project_artifacts VALUES (?, ?, ?, 'RAW_DATA_FILE', ?, ?, ?, ?, ?)",
                (f"ART-{uuid.uuid4().hex[:8].upper()}", pid, gate_no, f"Dữ liệu thô: {batch_title}", res["saved_data_file"], res["metrics_short"], current_user["user_id"], ts),
            )
        if res["saved_image_file"]:
            evidence_refs.append(res["saved_image_file"])
            conn.execute(
                "INSERT INTO rd_project_artifacts VALUES (?, ?, ?, 'RESULT_IMAGE', ?, ?, ?, ?, ?)",
                (f"ART-{uuid.uuid4().hex[:8].upper()}", pid, gate_no, f"Ảnh kết quả Gel/qPCR: {batch_title}", res["saved_image_file"], researcher_notes[:200], current_user["user_id"], ts),
            )
        if res["saved_chart_file"]:
            evidence_refs.append(res["saved_chart_file"])
            conn.execute(
                "INSERT INTO rd_project_artifacts VALUES (?, ?, ?, 'QC_CHART_IMAGE', ?, ?, ?, ?, ?)",
                (f"ART-{uuid.uuid4().hex[:8].upper()}", pid, gate_no, f"Biểu đồ Thống kê QC tự động: {batch_title}", res["saved_chart_file"], res["metrics_short"], current_user["user_id"], ts),
            )

        log_id = next_numeric_id(conn, "rd_experiment_logs", "log_id", "LOG-", pad=4)

        conn.execute(
            "INSERT INTO rd_experiment_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                log_id,
                pid,
                current_user["user_id"],
                gate_no,
                sop_code,
                batch_title,
                res["ai_analysis_vi"],
                res["metrics_short"],
                " | ".join(evidence_refs) if evidence_refs else "Ghi nhận trực tiếp trên hệ thống",
                ts,
            ),
        )
        conn.execute("UPDATE rd_projects SET updated_at = ? WHERE project_id = ?", (ts, pid))
        conn.commit()

        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã tính thống kê QC, lưu hình ảnh bằng chứng và hoàn tất phân tích chuyên môn AI cho lô '{batch_title}'!",
            "analysis": res,
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.post("/api/projects/{project_id}/ai-gate4-pilot")
    def ai_generate_gate4_pilot(
        project_id: str,
        req: GenerateProtocolRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        if int(p_row["current_gate"]) < 4:
            raise HTTPException(status_code=400, detail=f"Cổng Gate 4 đang khóa! Dự án hiện ở Gate {p_row['current_gate']} — cần hoàn tất thẩm định Gate 3 trước.")
        proj_dict = _serialize_project(conn, p_row, current_user)
        out_path, body_txt, meta = generate_gate4_pilot_transfer_docx(
            project=proj_dict, pilot_notes=req.focus_notes, author_name=current_user["full_name"], out_dir=get_artifacts_root()
        )
        ts = now_iso()
        conn.execute(
            "INSERT INTO rd_project_artifacts VALUES (?, ?, 4, 'PILOT_BMR_COA_DOCX', ?, ?, ?, ?, ?)",
            (f"ART-{uuid.uuid4().hex[:8].upper()}", pid, f"[Gate 4] Hồ sơ Chuyển giao Pilot BMR/COA/IFU ({out_path.name})", out_path.name, body_txt[:1500], current_user["user_id"], ts),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã xuất Hồ sơ Chuyển giao Sản xuất Pilot Gate 4 ({out_path.name})!",
            "download_url": f"/api/artifacts/{out_path.name}",
            "filename": out_path.name,
            "preview_markdown": body_txt,
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.post("/api/projects/{project_id}/ai-gate5-dhf-audit")
    def ai_generate_gate5_dhf(
        project_id: str,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        if int(p_row["current_gate"]) < 5:
            raise HTTPException(status_code=400, detail=f"Cổng Gate 5 đang khóa! Dự án hiện ở Gate {p_row['current_gate']} — cần hoàn tất 3 lô Pilot ở Gate 4 trước.")
        proj_dict = _serialize_project(conn, p_row, current_user)
        out_path, body_txt, meta = generate_gate5_dhf_audit_docx(
            project=proj_dict, author_name=current_user["full_name"], out_dir=get_artifacts_root()
        )
        ts = now_iso()
        conn.execute(
            "INSERT INTO rd_project_artifacts VALUES (?, ?, 5, 'DHF_AUDIT_GATE5_DOCX', ?, ?, ?, ?, ?)",
            (f"ART-{uuid.uuid4().hex[:8].upper()}", pid, f"[Gate 5] Báo cáo Kiểm toán Tổng thể DHF ({out_path.name})", out_path.name, body_txt[:1500], current_user["user_id"], ts),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã xuất Báo cáo Kiểm toán Hồ sơ Thiết kế Gate 5 ({out_path.name})!",
            "download_url": f"/api/artifacts/{out_path.name}",
            "filename": out_path.name,
            "preview_markdown": body_txt,
            "project": _serialize_project(conn, updated, current_user),
        }

    # -------------------------------------------------------------------------
    # INTERACTIVE MULTI-TURN AI CO-AUTHORING STUDIO & LIVE EDITABLE CANVAS (PER GATE)
    # -------------------------------------------------------------------------
    def _load_coauthor_state(conn: sqlite3.Connection, pid: str, gate_no: int) -> Dict[str, Any]:
        s_key = f"{pid}::GATE_{gate_no}"
        row = conn.execute("SELECT * FROM rd_coauthor_sessions WHERE session_key = ?", (s_key,)).fetchone()
        vers = conn.execute(
            "SELECT version_no, doc_title, canvas_markdown, saved_by, note, created_at FROM rd_canvas_versions WHERE session_key = ? ORDER BY version_no DESC LIMIT 20",
            (s_key,),
        ).fetchall()
        if not row:
            return {
                "session_key": s_key,
                "project_id": pid,
                "gate_number": gate_no,
                "doc_title": get_default_gate_doc_title(pid, gate_no),
                "canvas_markdown": "",
                "version_no": 0,
                "messages": [],
                "versions": [],
            }
        return {
            "session_key": s_key,
            "project_id": pid,
            "gate_number": gate_no,
            "doc_title": row["doc_title"],
            "canvas_markdown": row["canvas_markdown"],
            "version_no": int(row["version_no"]),
            "messages": json.loads(row["messages_json"] or "[]"),
            "versions": [dict(v) for v in vers],
        }

    @app.get("/api/projects/{project_id}/gates/{gate_number}/coauthor")
    def get_gate_coauthor_session(
        project_id: str,
        gate_number: int,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT 1 FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        return _load_coauthor_state(conn, pid, int(gate_number))

    @app.post("/api/projects/{project_id}/gates/{gate_number}/coauthor/chat")
    def post_gate_coauthor_chat(
        project_id: str,
        gate_number: int,
        req: CoAuthorChatRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        try:
            assert_can_contribute_execution(conn, dict(p_row), current_user, "tải lên số liệu thực nghiệm")
        except PermissionError as pe:
            raise HTTPException(status_code=403, detail=str(pe))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        cur_g = int(p_row["current_gate"])
        if int(gate_number) > cur_g:
            raise HTTPException(
                status_code=400,
                detail=f"Cổng Gate {gate_number} đang khóa (dự án hiện ở Gate {cur_g}). Vui lòng hoàn tất và duyệt mở cổng trước!",
            )

        proj_dict = _serialize_project(conn, p_row, current_user)
        state = _load_coauthor_state(conn, pid, int(gate_number))
        active_canvas = req.current_canvas_markdown if req.current_canvas_markdown.strip() else state["canvas_markdown"]
        active_title = req.doc_title.strip() if req.doc_title.strip() else state["doc_title"]

        turn_out = run_interactive_coauthor_turn(
            project=proj_dict,
            gate_number=int(gate_number),
            user_message=req.user_message.strip(),
            current_doc_title=active_title,
            current_canvas_markdown=active_canvas,
            chat_history=state["messages"],
            author_name=current_user["full_name"],
        )

        ts = now_iso()
        s_key = state["session_key"]
        new_ver = state["version_no"]
        final_canvas = turn_out["canvas_markdown"]

        if turn_out["canvas_updated"] and final_canvas.strip():
            new_ver = state["version_no"] + 1
            conn.execute(
                "INSERT INTO rd_canvas_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"VER-{uuid.uuid4().hex[:8].upper()}",
                    s_key,
                    new_ver,
                    turn_out["doc_title"],
                    final_canvas,
                    current_user["full_name"],
                    f"AI cập nhật theo yêu cầu: {req.user_message.strip()[:120]}",
                    ts,
                ),
            )

        msgs = list(state["messages"])
        msgs.append({
            "role": "user",
            "author": current_user["full_name"],
            "content": req.user_message.strip(),
            "created_at": ts,
        })
        msgs.append({
            "role": "assistant",
            "author": f"Chuyên gia AI ({turn_out['model_name']})",
            "content": turn_out["chat_reply"],
            "canvas_updated": turn_out["canvas_updated"],
            "version_after": new_ver,
            "created_at": ts,
        })

        conn.execute(
            "INSERT OR REPLACE INTO rd_coauthor_sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (s_key, pid, int(gate_number), turn_out["doc_title"], final_canvas, new_ver, json.dumps(msgs, ensure_ascii=False), ts),
        )
        conn.commit()

        log_agent_trace(
            conn, None, current_user["user_id"], f"RD_COAUTHOR_GATE{gate_number}_TURN",
            f"v{state['version_no']}", f"v{new_ver}",
            [{"project_id": pid, "gate": gate_number, "canvas_updated": turn_out["canvas_updated"]}],
            "ISO_13485_INTERACTIVE_DESIGN", None,
            f"Đồng soạn thảo Gate {gate_number} ({pid}) -> Phiên bản v{new_ver}",
            turn_out["llm_mode"], turn_out["model_name"], 0.0, turn_out["input_tokens"], turn_out["output_tokens"], 0.0,
        )
        return {
            "message": f"Đã phản hồi trao đổi & cập nhật bản thảo sang phiên bản v{new_ver}!" if turn_out["canvas_updated"] else "Đã gửi phản hồi trao đổi chuyên môn!",
            "session": _load_coauthor_state(conn, pid, int(gate_number)),
        }

    @app.post("/api/projects/{project_id}/gates/{gate_number}/coauthor/chat-stream")
    def post_gate_coauthor_chat_stream(
        project_id: str,
        gate_number: int,
        req: CoAuthorChatRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
    ):
        pid = project_id.strip().upper()
        conn_init = get_conn()
        p_row = conn_init.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            conn_init.close()
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        cur_g = int(p_row["current_gate"])
        if int(gate_number) > cur_g:
            conn_init.close()
            raise HTTPException(status_code=400, detail=f"Cổng Gate {gate_number} đang khóa (dự án đang ở Gate {cur_g})!")

        proj_dict = _serialize_project(conn_init, p_row, current_user)
        state = _load_coauthor_state(conn_init, pid, int(gate_number))
        conn_init.close()

        active_canvas = req.current_canvas_markdown if req.current_canvas_markdown.strip() else state["canvas_markdown"]
        active_title = req.doc_title.strip() if req.doc_title.strip() else state["doc_title"]

        def event_gen():
            try:
                for item in stream_interactive_coauthor_turn(
                    project=proj_dict,
                    gate_number=int(gate_number),
                    user_message=req.user_message.strip(),
                    current_doc_title=active_title,
                    current_canvas_markdown=active_canvas,
                    chat_history=state["messages"],
                    author_name=current_user["full_name"],
                ):
                    if item.get("_streaming"):
                        yield "data: " + json.dumps({"type": "delta", "chat": item["chat_preview"], "canvas": item["canvas_preview"]}, ensure_ascii=False) + "\n\n"
                    else:
                        conn_fin = get_conn()
                        try:
                            ts = now_iso()
                            s_key = state["session_key"]
                            new_ver = state["version_no"]
                            final_canvas = item["canvas_markdown"]
                            if item["canvas_updated"] and final_canvas.strip():
                                new_ver = state["version_no"] + 1
                                conn_fin.execute(
                                    "INSERT INTO rd_canvas_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                    (
                                        f"VER-{uuid.uuid4().hex[:8].upper()}",
                                        s_key,
                                        new_ver,
                                        item["doc_title"],
                                        final_canvas,
                                        current_user["full_name"],
                                        f"AI cập nhật theo yêu cầu: {req.user_message.strip()[:120]}",
                                        ts,
                                    ),
                                )
                            msgs = list(state["messages"])
                            msgs.append({"role": "user", "author": current_user["full_name"], "content": req.user_message.strip(), "created_at": ts})
                            msgs.append({
                                "role": "assistant",
                                "author": f"Chuyên gia AI ({item['model_name']})",
                                "content": item["chat_reply"],
                                "canvas_updated": item["canvas_updated"],
                                "version_after": new_ver,
                                "created_at": ts,
                            })
                            conn_fin.execute(
                                "INSERT OR REPLACE INTO rd_coauthor_sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                (s_key, pid, int(gate_number), item["doc_title"], final_canvas, new_ver, json.dumps(msgs, ensure_ascii=False), ts),
                            )
                            conn_fin.commit()
                            saved_session = _load_coauthor_state(conn_fin, pid, int(gate_number))
                        finally:
                            conn_fin.close()
                        yield "data: " + json.dumps({"type": "done", "session": saved_session}, ensure_ascii=False) + "\n\n"
            except Exception as exc:
                yield "data: " + json.dumps({"type": "error", "detail": str(exc)}, ensure_ascii=False) + "\n\n"

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    @app.put("/api/projects/{project_id}/gates/{gate_number}/coauthor/canvas")
    def save_manual_canvas_edit(
        project_id: str,
        gate_number: int,
        req: SaveCanvasManualRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        try:
            assert_project_not_locked(dict(p_row), "lưu chỉnh sửa bản thảo tài liệu")
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        if int(gate_number) > int(p_row["current_gate"]):
            raise HTTPException(status_code=400, detail=f"Cổng Gate {gate_number} đang khóa!")

        state = _load_coauthor_state(conn, pid, int(gate_number))
        s_key = state["session_key"]
        new_ver = state["version_no"] + 1
        ts = now_iso()

        conn.execute(
            "INSERT INTO rd_canvas_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"VER-{uuid.uuid4().hex[:8].upper()}",
                s_key,
                new_ver,
                req.doc_title.strip(),
                req.canvas_markdown,
                current_user["full_name"],
                req.change_note.strip(),
                ts,
            ),
        )
        conn.execute(
            "INSERT OR REPLACE INTO rd_coauthor_sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (s_key, pid, int(gate_number), req.doc_title.strip(), req.canvas_markdown, new_ver, json.dumps(state["messages"], ensure_ascii=False), ts),
        )
        conn.commit()
        return {
            "message": f"Đã lưu bản chỉnh sửa tay thành công (Phiên bản v{new_ver})! Ở lượt trao đổi tiếp theo, AI sẽ đọc chính bản v{new_ver} này.",
            "session": _load_coauthor_state(conn, pid, int(gate_number)),
        }

    @app.post("/api/projects/{project_id}/gates/{gate_number}/coauthor/export")
    def export_refined_canvas_file(
        project_id: str,
        gate_number: int,
        req: ExportCanvasRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        import re as _re

        pid = project_id.strip().upper()
        p_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {pid}.")
        if int(gate_number) > int(p_row["current_gate"]):
            raise HTTPException(status_code=400, detail=f"Cổng Gate {gate_number} đang khóa!")

        proj_dict = _serialize_project(conn, p_row, current_user)
        state = _load_coauthor_state(conn, pid, int(gate_number))
        ver_no = max(1, state["version_no"])
        ts = now_iso()

        # Lưu luôn nội dung hiện tại trước khi kết xuất để đồng bộ phiên bản
        s_key = state["session_key"]
        conn.execute(
            "INSERT OR REPLACE INTO rd_coauthor_sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (s_key, pid, int(gate_number), req.doc_title.strip(), req.canvas_markdown, ver_no, json.dumps(state["messages"], ensure_ascii=False), ts),
        )

        if req.export_format == "docx":
            out_path = export_canvas_to_iso_docx(
                project=proj_dict,
                gate_number=int(gate_number),
                doc_title=req.doc_title.strip(),
                canvas_markdown=req.canvas_markdown,
                version_no=ver_no,
                author_name=current_user["full_name"],
                out_dir=get_artifacts_root(),
            )
            art_type = f"COAUTHOR_GATE{gate_number}_DOCX"
            label = f"[Gate {gate_number} • Bản chốt v{ver_no}] {req.doc_title.strip()}"
        else:
            out_path = export_canvas_to_lab_xlsx(
                project=proj_dict,
                gate_number=int(gate_number),
                doc_title=req.doc_title.strip(),
                canvas_markdown=req.canvas_markdown,
                version_no=ver_no,
                author_name=current_user["full_name"],
                out_dir=get_artifacts_root(),
            )
            art_type = f"COAUTHOR_GATE{gate_number}_XLSX"
            label = f"[Gate {gate_number} • Bảng Excel v{ver_no}] {req.doc_title.strip()}"

        conn.execute(
            "INSERT INTO rd_project_artifacts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"ART-{uuid.uuid4().hex[:8].upper()}", pid, int(gate_number), art_type, label, out_path.name, req.canvas_markdown[:1000], current_user["user_id"], ts),
        )

        # Nếu là Gate 1 và trong bản thảo có định nghĩa các mã `SOP-...`, tự động đồng bộ danh sách SOP của dự án!
        if int(gate_number) == 1:
            found_sops = _re.findall(r"(SOP-[A-Z0-9-]+[:\s—-]+[^\n|#]+)", req.canvas_markdown)
            if found_sops:
                clean_sops = []
                for s in found_sops:
                    s_cl = _re.sub(r"\*\*", "", s).strip()
                    if s_cl not in clean_sops:
                        clean_sops.append(s_cl[:140])
                if clean_sops:
                    conn.execute("UPDATE rd_projects SET sops_json = ?, updated_at = ? WHERE project_id = ?", (json.dumps(clean_sops[:10], ensure_ascii=False), ts, pid))

        conn.commit()
        updated = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {
            "message": f"Đã chốt và xuất tệp '{out_path.name}' (Phiên bản v{ver_no}) lưu vào Hồ sơ Gate {gate_number}!",
            "download_url": f"/api/artifacts/{out_path.name}",
            "filename": out_path.name,
            "project": _serialize_project(conn, updated, current_user),
        }

    @app.post("/api/tools/primer-qc")
    def run_primer_biophysics_qc(
        req: PrimerCheckRequest,
        current_user: Dict[str, Any] = Depends(get_current_user),
    ):
        try:
            return analyze_pcr_primers(
                forward_seq=req.forward_seq,
                reverse_seq=req.reverse_seq,
                probe_seq=req.probe_seq,
                target_description=req.target_description,
            )
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

    @app.post("/api/admin/reset")
    def reset_demo_database(current_user: Dict[str, Any] = Depends(get_current_user)):
        if current_user["role"] not in ("APPROVER", "SUPPORT", "ADMIN"):
            raise HTTPException(status_code=403, detail="Chỉ tài khoản Quản lý/Hỗ trợ mới được reset dữ liệu demo.")
        counts = seed_all(reset=True)
        return {"status": "RESET_AND_SEEDED_OK", "counts": counts}

    return app


app = create_app()
