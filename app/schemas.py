# -*- coding: utf-8 -*-
"""Pydantic Schemas, Strict Enums & Structured Output Validation cho Đề 03."""
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator


class UserRole(str, Enum):
    REQUESTER = "REQUESTER"
    SUPPORT = "SUPPORT"
    APPROVER = "APPROVER"
    ADMIN = "ADMIN"


class TicketCategory(str, Enum):
    SOFTWARE_LIMS_SUPPORT = "SOFTWARE_LIMS_SUPPORT"               # Hỗ trợ phần mềm thiết bị / LIMS
    EQUIPMENT_REAGENT_ALLOCATION = "EQUIPMENT_REAGENT_ALLOCATION" # Cấp thiết bị Lab / Xuất kho Enzyme lõi
    PROJECT_GATE_ACCESS = "PROJECT_GATE_ACCESS"                   # Cấp quyền ứng dụng/NAS & Mở Cổng dự án R&D


class PriorityLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class TicketState(str, Enum):
    NEW = "NEW"
    TRIAGE = "TRIAGE"
    NEED_INFO = "NEED_INFO"
    PLANNED = "PLANNED"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    EXECUTED = "EXECUTED"
    REJECTED = "REJECTED"
    CLOSED = "CLOSED"
    ESCALATED_ERROR = "ESCALATED_ERROR"


class TriageStructuredOutput(BaseModel):
    """Schema đầu ra có cấu trúc bắt buộc từ LLM (validate nghiêm ngặt bằng Pydantic)."""
    category: TicketCategory
    extracted_target_id: Optional[str] = Field(
        default=None,
        description="Mã thiết bị (EQ-*), mã lô enzyme (ENZ-*), hoặc mã ứng dụng/kho dữ liệu (APP-* / NAS-*)",
    )
    requested_quantity: Optional[int] = Field(default=1, ge=1, le=1000)
    duration_days: Optional[int] = Field(default=None, ge=1, le=365)
    justification: Optional[str] = Field(default=None, description="Mục đích sử dụng / Mã đề tài liên quan")
    urgency_signal: str = Field(
        default="NORMAL",
        description="Một trong: PRODUCTION_STOP, IVD_VALIDATION_BLOCKER, STANDARD_RD, GENERAL_INQUIRY",
    )
    missing_fields: List[str] = Field(default_factory=list)
    clarification_question_vi: Optional[str] = Field(default=None)
    cited_policy_ids: List[str] = Field(default_factory=list)
    assigned_support_id: str = Field(default="NV-ABT-03")
    proposed_action_summary_vi: str
    suspected_prompt_injection: bool = Field(default=False)

    @field_validator("urgency_signal")
    @classmethod
    def check_urgency_enum(cls, v: str) -> str:
        allowed = {"PRODUCTION_STOP", "IVD_VALIDATION_BLOCKER", "STANDARD_RD", "GENERAL_INQUIRY"}
        v_up = (v or "STANDARD_RD").strip().upper()
        return v_up if v_up in allowed else "STANDARD_RD"


class LoginRequest(BaseModel):
    username: str
    password: str


class CreateTicketRequest(BaseModel):
    title: str = Field(..., min_length=5, max_length=250)
    description: str = Field(..., min_length=5, max_length=4000)
    # Nếu client cố tình truyền role hoặc approver giả mạo vào body sẽ bị kiểm tra chặn ở backend
    client_claimed_role: Optional[str] = None
    client_claimed_approver: Optional[str] = None


class SupplementTicketRequest(BaseModel):
    additional_info: str = Field(..., min_length=2, max_length=2000)


class UpdatePayloadRequest(BaseModel):
    """Dùng để kiểm thử kịch bản sửa payload sau khi đã phê duyệt (phải hủy hiệu lực approval cũ!)."""
    target_id: str
    requested_quantity: int = Field(default=1, ge=1, le=1000)
    justification: str


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(APPROVE|REJECT)$")
    comment: str = Field(default="", max_length=1000)
    idempotency_key: str = Field(..., min_length=4, max_length=120)
    # Trường bẫy kiểm thử nếu client cố giả mạo approver_id khác với user đăng nhập
    spoofed_approver_id: Optional[str] = None


class ExecuteTicketRequest(BaseModel):
    idempotency_key: str = Field(..., min_length=4, max_length=120)
    simulate_timeout_after_commit: bool = Field(default=False)


class CreateRDProjectRequest(BaseModel):
    project_type: str = Field(default="NEW_RD", pattern="^(NEW_RD|ECR_IMPROVEMENT)$")
    title: str = Field(..., min_length=5, max_length=250)
    product_line: str = Field(..., min_length=3, max_length=120)
    objective_summary: str = Field(..., min_length=10, max_length=2000)
    kpi_targets: List[str] = Field(default_factory=list)
    nas_folder_id: str = Field(default="NAS-PRJ-IVD-EXTR")


class CreateExperimentLogRequest(BaseModel):
    sop_code: str = Field(..., min_length=3, max_length=80)
    batch_title: str = Field(..., min_length=5, max_length=200)
    result_summary: str = Field(..., min_length=10, max_length=2000)
    measured_metrics: str = Field(..., min_length=3, max_length=500)
    evidence_file_ref: str = Field(default="NAS://03_Thuc_Nghiem_Toi_Uu/Raw_Data_va_Hinh_Anh/", max_length=400)


class RequestGateAdvanceRequest(BaseModel):
    achievement_summary: str = Field(..., min_length=10, max_length=2000)


class GenerateProtocolRequest(BaseModel):
    focus_notes: str = Field(default="", max_length=2000)


class GenerateDoeWorksheetRequest(BaseModel):
    experiment_goal: str = Field(..., min_length=5, max_length=1000)


class PrimerCheckRequest(BaseModel):
    forward_seq: str = Field(..., min_length=12, max_length=80)
    reverse_seq: str = Field(..., min_length=12, max_length=80)
    probe_seq: str = Field(default="", max_length=80)
    target_description: str = Field(default="Mục tiêu khuếch đại PCR/qPCR", max_length=300)


class CoAuthorChatRequest(BaseModel):
    user_message: str = Field(..., min_length=2, max_length=6000)
    doc_title: str = Field(default="", max_length=300)
    current_canvas_markdown: str = Field(default="", max_length=60000)


class SaveCanvasManualRequest(BaseModel):
    doc_title: str = Field(..., min_length=3, max_length=300)
    canvas_markdown: str = Field(..., min_length=5, max_length=60000)
    change_note: str = Field(default="Nghiên cứu viên chỉnh sửa trực tiếp trên bản thảo", max_length=500)


class ExportCanvasRequest(BaseModel):
    export_format: str = Field(..., pattern="^(docx|xlsx)$")
    doc_title: str = Field(..., min_length=3, max_length=300)
    canvas_markdown: str = Field(..., min_length=5, max_length=60000)



