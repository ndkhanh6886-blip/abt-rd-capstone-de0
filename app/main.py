# -*- coding: utf-8 -*-
"""
FastAPI Backend cho Đề 03: Trợ lý Xử lý Yêu cầu Nội bộ R&D (ABT Biotech R&D Service Desk)
- Cưỡng chế Phân quyền RBAC 100% tại Server qua Signed HMAC Token (`verify_backend_token`).
- Chống giả mạo `role` / `approver_id` từ client, chống tự phê duyệt (`POL-11`), chống Prompt Injection (`POL-12`).
- Khóa băm SHA-256 của Payload khi phê duyệt (`POL-13`) và chống thực thi lặp qua `idempotency_key` (`POL-14`).
"""
import json
import os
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
    normalize_ticket_fingerprint,
    now_iso,
    verify_backend_token,
)
from app.schemas import (
    ApprovalDecisionRequest,
    CoAuthorChatRequest,
    CreateExperimentLogRequest,
    CreateRDProjectRequest,
    CreateTicketRequest,
    ExecuteTicketRequest,
    ExportCanvasRequest,
    GenerateDoeWorksheetRequest,
    GenerateProtocolRequest,
    LoginRequest,
    PrimerCheckRequest,
    RequestGateAdvanceRequest,
    SaveCanvasManualRequest,
    SupplementTicketRequest,
    UpdatePayloadRequest,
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
        conn.close()
        if cnt == 0 or prj_cnt == 0:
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

        # Sinh mã Ticket tăng dần an toàn
        max_row = conn.execute("SELECT ticket_id FROM tickets ORDER BY ticket_id DESC LIMIT 1").fetchone()
        next_num = 1
        if max_row and max_row["ticket_id"].startswith("TCK-"):
            try:
                next_num = int(max_row["ticket_id"].split("-")[1]) + 1
            except ValueError:
                next_num = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] + 1
        ticket_id = f"TCK-{next_num:04d}"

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
        lead = conn.execute("SELECT full_name, specialty FROM users WHERE user_id = ?", (p["lead_user_id"],)).fetchone()
        p["lead_name"] = lead["full_name"] if lead else p["lead_user_id"]
        p["lead_specialty"] = lead["specialty"] if lead else ""
        p["current_gate_label"] = GATE_NAMES.get(int(p["current_gate"]), f"Gate {p['current_gate']}")
        p["kpi_targets"] = json.loads(p.get("kpi_targets_json") or "[]")
        p["sops"] = json.loads(p.get("sops_json") or "[]")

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

    @app.get("/api/projects")
    def list_rd_projects(
        current_user: Dict[str, Any] = Depends(get_current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        rows = conn.execute("SELECT * FROM rd_projects ORDER BY updated_at DESC, project_id ASC").fetchall()
        return {
            "gate_definitions": GATE_NAMES,
            "stage_gate_blueprints": STAGE_GATE_BLUEPRINTS,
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
        prefix = "ECR-2026-" if req.project_type == "ECR_IMPROVEMENT" else "RD-2026-"
        rows = conn.execute("SELECT project_id FROM rd_projects WHERE project_id LIKE ?", (f"{prefix}%",)).fetchall()
        next_idx = len(rows) + 1
        pid = f"{prefix}{next_idx:03d}"
        while conn.execute("SELECT 1 FROM rd_projects WHERE project_id = ?", (pid,)).fetchone():
            next_idx += 1
            pid = f"{prefix}{next_idx:03d}"

        init_gate = 1 if req.project_type == "ECR_IMPROVEMENT" else 0
        default_sops = [
            f"SOP-{pid}-01: Khảo sát thông số cơ sở & độ tương thích vật liệu",
            f"SOP-{pid}-02: Tối ưu công thức & kiểm tra độ lặp lại nội bộ",
            f"SOP-{pid}-03: Thẩm định hiệu năng & độ ổn định theo ISO 13485",
        ]
        conn.execute(
            "INSERT INTO rd_projects VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?, ?)",
            (
                pid,
                req.title.strip(),
                req.product_line.strip(),
                req.project_type,
                current_user["user_id"],
                init_gate,
                req.objective_summary.strip(),
                json.dumps(req.kpi_targets or ["Đạt chỉ tiêu độ lặp lại CV <= 3%", "Đạt độ ổn định tăng tốc 37°C"], ensure_ascii=False),
                json.dumps(default_sops, ensure_ascii=False),
                req.nas_folder_id.strip().upper(),
                now_iso(),
            ),
        )
        conn.commit()
        new_row = conn.execute("SELECT * FROM rd_projects WHERE project_id = ?", (pid,)).fetchone()
        return {"message": f"Đã khởi tạo hồ sơ dự án {pid} thành công!", "project": _serialize_project(conn, new_row, current_user)}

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

        cnt = conn.execute("SELECT COUNT(*) FROM rd_experiment_logs").fetchone()[0] + 1
        log_id = f"LOG-{cnt:04d}"
        while conn.execute("SELECT 1 FROM rd_experiment_logs WHERE log_id = ?", (log_id,)).fetchone():
            cnt += 1
            log_id = f"LOG-{cnt:04d}"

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
        cur_g = int(p_row["current_gate"])
        if cur_g >= 5:
            raise HTTPException(status_code=400, detail="Dự án đã hoàn tất Gate 5 (Thương mại hóa).")

        next_g = cur_g + 1
        title = f"[Mở Cổng Dự án {pid}] Trình duyệt chuyển từ Gate {cur_g} sang Gate {next_g}"
        desc = (
            f"Đề nghị phê duyệt mở khóa cổng giai đoạn GATE-RELEASE-APPROVAL cho đề tài {pid} ({p_row['title']}) "
            f"từ Gate {cur_g} sang Gate {next_g}. Kết quả đạt được & chỉ tiêu định lượng: {req.achievement_summary.strip()}"
        )

        max_row = conn.execute("SELECT ticket_id FROM tickets ORDER BY ticket_id DESC LIMIT 1").fetchone()
        next_num = int(max_row["ticket_id"].split("-")[1]) + 1 if (max_row and max_row["ticket_id"].startswith("TCK-")) else 1
        ticket_id = f"TCK-{next_num:04d}"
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
        parsed = parse_uploaded_fm01_xlsx(raw)
        req_obj = CreateRDProjectRequest(**parsed)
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

        cnt = conn.execute("SELECT COUNT(*) FROM rd_experiment_logs").fetchone()[0] + 1
        log_id = f"LOG-{cnt:04d}"
        while conn.execute("SELECT 1 FROM rd_experiment_logs WHERE log_id = ?", (log_id,)).fetchone():
            cnt += 1
            log_id = f"LOG-{cnt:04d}"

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
