# -*- coding: utf-8 -*-
"""
Quản lý Cơ sở dữ liệu SQLite Bền vững, Xác thực Phiên phía Backend (Signed HMAC Token),
Khóa Băm Payload (Payload Tamper Check) & Chống Thực thi Trùng lặp (Idempotency Key).
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent


def get_db_path() -> Path:
    rel = os.environ.get("DB_PATH", "data/abt_rd_service_desk.sqlite3")
    p = Path(rel)
    return p if p.is_absolute() else (ROOT_DIR / p)


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def get_conn(db_path: Optional[Path] = None) -> sqlite3.Connection:
    target = db_path or get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def compute_payload_hash(payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalize_ticket_fingerprint(requester_id: str, title: str, description: str) -> str:
    """
    Thuật toán Hash Map Fingerprint (O(1) lookup) để phát hiện nhanh yêu cầu gửi trùng:
    Chuẩn hóa chữ thường, loại bỏ dấu câu/khoảng trắng thừa và băm cùng người gửi.
    """
    raw = f"{requester_id.upper()}::{title.lower()}::{description.lower()}"
    tokens = re.findall(r"[a-z0-9àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ_-]+", raw)
    norm = " ".join(tokens)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def hash_password(pw: str) -> str:
    return hashlib.sha256(f"ABT_SALT::{pw}".encode("utf-8")).hexdigest()


def issue_backend_token(user_id: str, username: str) -> str:
    """Tạo token xác thực có chữ ký HMAC-SHA256 tại server; role luôn được tra lại từ DB tại server."""
    secret = os.environ.get("APP_SECRET_KEY", "abt-rd-capstone-demo-secret-2026")
    msg = f"{user_id}:{username}"
    sig = hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{msg}:{sig}"


def verify_backend_token(token: str, conn: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    """Server tự xác thực chữ ký token và truy xuất danh tính/role trực tiếp từ DB (tuyệt đối không tin client)."""
    if not token or token.count(":") != 2:
        return None
    user_id, username, sig = token.split(":", 2)
    secret = os.environ.get("APP_SECRET_KEY", "abt-rd-capstone-demo-secret-2026")
    expected_sig = hmac.new(secret.encode("utf-8"), f"{user_id}:{username}".encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    row = conn.execute("SELECT * FROM users WHERE user_id = ? AND username = ?", (user_id, username)).fetchone()
    return dict(row) if row else None


def redact_sensitive_text(text: str) -> str:
    if not text:
        return ""
    out = re.sub(r"sk-ant-[A-Za-z0-9_-]+", "[REDACTED_API_KEY]", str(text))
    out = re.sub(r"Bearer\s+[A-Za-z0-9:._-]+", "Bearer [REDACTED_TOKEN]", out)
    out = re.sub(r"(password|mat_khau|secret)\s*[:=]\s*\S+", r"\1=[REDACTED]", out, flags=re.IGNORECASE)
    return out


def next_numeric_id(conn: sqlite3.Connection, table: str, pk_col: str, prefix: str, pad: int = 4) -> str:
    """
    Sinh mã định danh tuần tự an toàn theo giá trị số học (thay cho ORDER BY chuỗi dễ lỗi khi >= 10000
    hoặc COUNT(*) + 1 dễ xung đột khi có bản ghi bị xóa).
    """
    rows = conn.execute(
        f"SELECT {pk_col} FROM {table} WHERE {pk_col} LIKE ?",
        (f"{prefix}%",),
    ).fetchall()
    max_num = 0
    plen = len(prefix)
    for r in rows:
        raw_id = str(r[0] or "")
        suffix = raw_id[plen:]
        if suffix.isdigit():
            val = int(suffix)
            if val > max_num:
                max_num = val
    next_val = max_num + 1
    candidate = f"{prefix}{next_val:0{pad}d}"
    while conn.execute(f"SELECT 1 FROM {table} WHERE {pk_col} = ?", (candidate,)).fetchone():
        next_val += 1
        candidate = f"{prefix}{next_val:0{pad}d}"
    return candidate


def init_schema(conn: sqlite3.Connection):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            full_name TEXT NOT NULL,
            role TEXT NOT NULL,
            department TEXT NOT NULL,
            specialty TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS policies (
            policy_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            requires_approval INTEGER NOT NULL DEFAULT 0,
            sla_hours INTEGER NOT NULL DEFAULT 24,
            effective_date TEXT NOT NULL,
            content TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS assets_and_apps (
            asset_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            asset_type TEXT NOT NULL,
            available_qty INTEGER NOT NULL DEFAULT 1,
            unit TEXT NOT NULL,
            requires_approval INTEGER NOT NULL DEFAULT 1,
            owner_support_id TEXT NOT NULL,
            description TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id TEXT PRIMARY KEY,
            requester_id TEXT NOT NULL REFERENCES users(user_id),
            assigned_support_id TEXT REFERENCES users(user_id),
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT,
            priority TEXT,
            sla_hours INTEGER,
            state TEXT NOT NULL,
            missing_fields_json TEXT DEFAULT '[]',
            clarification_question TEXT,
            cited_policies_json TEXT DEFAULT '[]',
            action_plan_summary TEXT,
            payload_json TEXT DEFAULT '{}',
            payload_sha256 TEXT,
            duplicate_of_id TEXT,
            fingerprint_hash TEXT,
            requires_approval INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_tickets_fingerprint ON tickets(fingerprint_hash);
        CREATE INDEX IF NOT EXISTS idx_tickets_requester ON tickets(requester_id);

        CREATE TABLE IF NOT EXISTS approvals (
            approval_id TEXT PRIMARY KEY,
            ticket_id TEXT NOT NULL REFERENCES tickets(ticket_id),
            approver_id TEXT NOT NULL REFERENCES users(user_id),
            decision TEXT NOT NULL,
            approved_payload_sha256 TEXT NOT NULL,
            is_valid INTEGER NOT NULL DEFAULT 1,
            comment TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_grants_and_allocations (
            grant_id TEXT PRIMARY KEY,
            ticket_id TEXT UNIQUE NOT NULL REFERENCES tickets(ticket_id),
            beneficiary_user_id TEXT NOT NULL REFERENCES users(user_id),
            target_id TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            approval_id TEXT,
            granted_at TEXT NOT NULL,
            details TEXT
        );

        CREATE TABLE IF NOT EXISTS idempotency_records (
            idempotency_key TEXT PRIMARY KEY,
            operation TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_projects (
            project_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            product_line TEXT NOT NULL,
            project_type TEXT NOT NULL,
            project_level TEXT NOT NULL DEFAULT 'CAP_CONG_TY',
            research_year INTEGER NOT NULL DEFAULT 2026,
            lifecycle_state TEXT NOT NULL DEFAULT 'IN_PROGRESS',
            lead_user_id TEXT NOT NULL REFERENCES users(user_id),
            current_gate INTEGER NOT NULL DEFAULT 1,
            gate_status TEXT NOT NULL DEFAULT 'ACTIVE',
            objective_summary TEXT NOT NULL,
            kpi_targets_json TEXT NOT NULL DEFAULT '[]',
            sops_json TEXT NOT NULL DEFAULT '[]',
            nas_folder_id TEXT NOT NULL,
            start_date TEXT NOT NULL DEFAULT '2026-01-15',
            end_date TEXT NOT NULL DEFAULT '2026-12-31',
            extended_end_date TEXT,
            approved_budget_vnd REAL NOT NULL DEFAULT 0.0,
            review_comment TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_experiment_logs (
            log_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES rd_projects(project_id) ON DELETE CASCADE,
            author_id TEXT NOT NULL REFERENCES users(user_id),
            gate_number INTEGER NOT NULL,
            sop_code TEXT NOT NULL,
            batch_title TEXT NOT NULL,
            result_summary TEXT NOT NULL,
            measured_metrics TEXT NOT NULL,
            evidence_file_ref TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_project_artifacts (
            artifact_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES rd_projects(project_id) ON DELETE CASCADE,
            gate_number INTEGER NOT NULL,
            artifact_type TEXT NOT NULL,
            title TEXT NOT NULL,
            filename TEXT NOT NULL,
            summary_text TEXT,
            author_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_coauthor_sessions (
            session_key TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES rd_projects(project_id) ON DELETE CASCADE,
            gate_number INTEGER NOT NULL,
            doc_title TEXT NOT NULL,
            canvas_markdown TEXT NOT NULL DEFAULT '',
            version_no INTEGER NOT NULL DEFAULT 0,
            messages_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_canvas_versions (
            version_id TEXT PRIMARY KEY,
            session_key TEXT NOT NULL,
            version_no INTEGER NOT NULL,
            doc_title TEXT NOT NULL,
            canvas_markdown TEXT NOT NULL,
            saved_by TEXT NOT NULL,
            note TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_project_members (
            member_record_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES rd_projects(project_id) ON DELETE CASCADE,
            user_id TEXT NOT NULL REFERENCES users(user_id),
            member_role TEXT NOT NULL,
            task_assignment TEXT NOT NULL DEFAULT '',
            contribution_pct REAL NOT NULL CHECK(contribution_pct > 0 AND contribution_pct <= 100),
            joined_at TEXT NOT NULL,
            UNIQUE(project_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS rd_project_milestones (
            milestone_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES rd_projects(project_id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            gate_number INTEGER NOT NULL DEFAULT 1,
            due_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING',
            progress_pct INTEGER NOT NULL DEFAULT 0 CHECK(progress_pct >= 0 AND progress_pct <= 100),
            report_note TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_budget_items (
            budget_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES rd_projects(project_id) ON DELETE CASCADE,
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            allocated_vnd REAL NOT NULL CHECK(allocated_vnd >= 0),
            spent_vnd REAL NOT NULL DEFAULT 0.0 CHECK(spent_vnd >= 0),
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_scientific_outputs (
            output_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES rd_projects(project_id) ON DELETE CASCADE,
            output_type TEXT NOT NULL,
            title TEXT NOT NULL,
            journal_or_code TEXT NOT NULL DEFAULT '',
            published_date TEXT NOT NULL,
            evidence_ref TEXT NOT NULL DEFAULT '',
            author_id TEXT NOT NULL REFERENCES users(user_id),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rd_lifecycle_history (
            history_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES rd_projects(project_id) ON DELETE CASCADE,
            actor_id TEXT NOT NULL REFERENCES users(user_id),
            from_state TEXT NOT NULL,
            to_state TEXT NOT NULL,
            comment TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_rd_members_proj ON rd_project_members(project_id);
        CREATE INDEX IF NOT EXISTS idx_rd_milestones_proj ON rd_project_milestones(project_id);
        CREATE INDEX IF NOT EXISTS idx_rd_budget_proj ON rd_budget_items(project_id);
        CREATE INDEX IF NOT EXISTS idx_rd_outputs_proj ON rd_scientific_outputs(project_id);

        CREATE TABLE IF NOT EXISTS agent_traces (
            trace_id TEXT PRIMARY KEY,
            ticket_id TEXT,
            actor_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            state_before TEXT,
            state_after TEXT,
            tools_called_json TEXT NOT NULL,
            policy_applied TEXT,
            approval_id TEXT,
            outcome TEXT NOT NULL,
            llm_mode TEXT NOT NULL,
            model_name TEXT NOT NULL,
            latency_ms REAL NOT NULL DEFAULT 0.0,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL
        );
        """
    )
    # Tự động nâng cấp lược đồ an toàn (Auto-Migration) nếu tệp SQLite cũ thiếu cột mới trong rd_projects
    existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(rd_projects)").fetchall()}
    migrations = [
        ("project_level", "TEXT NOT NULL DEFAULT 'CAP_CONG_TY'"),
        ("research_year", "INTEGER NOT NULL DEFAULT 2026"),
        ("lifecycle_state", "TEXT NOT NULL DEFAULT 'IN_PROGRESS'"),
        ("start_date", "TEXT NOT NULL DEFAULT '2026-01-15'"),
        ("end_date", "TEXT NOT NULL DEFAULT '2026-12-31'"),
        ("extended_end_date", "TEXT"),
        ("approved_budget_vnd", "REAL NOT NULL DEFAULT 0.0"),
        ("review_comment", "TEXT NOT NULL DEFAULT ''"),
        ("created_at", "TEXT NOT NULL DEFAULT ''"),
    ]
    for col_name, col_ddl in migrations:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE rd_projects ADD COLUMN {col_name} {col_ddl};")
    conn.commit()
