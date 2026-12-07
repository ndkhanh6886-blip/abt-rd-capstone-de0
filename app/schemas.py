# -*- coding: utf-8 -*-
"""Pydantic Schemas, Strict Enums & Structured Output Validation cho Đề 03 & Quản lý NCKH."""
import datetime as dt
from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator, model_validator


def _validate_iso_date(val: str, field_label: str) -> str:
    s = (val or "").strip()
    try:
        dt.date.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f"{field_label} phải có định dạng ngày hợp lệ YYYY-MM-DD (nhận được: '{val}').") from exc
    return s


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


class ResearchLifecycleState(str, Enum):
    DRAFT = "DRAFT"                             # Nháp
    SUBMITTED = "SUBMITTED"                     # Đã nộp đăng ký
    UNDER_REVIEW = "UNDER_REVIEW"               # Đang xét duyệt / Phản biện
    REVISION_REQUESTED = "REVISION_REQUESTED"   # Yêu cầu chỉnh sửa
    APPROVED = "APPROVED"                       # Đã phê duyệt
    IN_PROGRESS = "IN_PROGRESS"                 # Đang triển khai
    MIDTERM_REPORTED = "MIDTERM_REPORTED"       # Báo cáo giữa kỳ
    PENDING_ACCEPTANCE = "PENDING_ACCEPTANCE"   # Chờ nghiệm thu
    COMPLETED = "COMPLETED"                     # Đã nghiệm thu / Hoàn thành
    EXTENDED = "EXTENDED"                       # Gia hạn
    SUSPENDED = "SUSPENDED"                     # Đình chỉ
    CANCELLED = "CANCELLED"                     # Hủy


class ProjectLevel(str, Enum):
    CAP_CONG_TY = "CAP_CONG_TY"         # Đề tài R&D Trọng điểm Cấp Công ty
    CAP_BO_SO = "CAP_BO_SO"             # Đề tài Hợp tác KH&CN Cấp Sở / Bộ
    CAI_TIEN_ECR = "CAI_TIEN_ECR"       # Đề tài Cải tiến Kỹ thuật Sản phẩm (ECR)


class CreateRDProjectRequest(BaseModel):
    project_type: str = Field(default="NEW_RD", pattern="^(NEW_RD|ECR_IMPROVEMENT)$")
    project_level: ProjectLevel = Field(default=ProjectLevel.CAP_CONG_TY)
    research_year: int = Field(default=2026, ge=2020, le=2035)
    title: str = Field(..., min_length=5, max_length=300)
    product_line: str = Field(..., min_length=3, max_length=120)
    objective_summary: str = Field(..., min_length=10, max_length=3000)
    kpi_targets: List[str] = Field(default_factory=list)
    sops: List[str] = Field(default_factory=list)
    nas_folder_id: str = Field(default="NAS-PRJ-IVD-EXTR", min_length=3, max_length=80)
    start_date: str = Field(default="2026-01-15")
    end_date: str = Field(default="2026-12-31")
    approved_budget_vnd: float = Field(default=120_000_000.0, ge=0.0, le=50_000_000_000.0)

    @field_validator("title", "product_line", "objective_summary", "nas_folder_id")
    @classmethod
    def check_not_blank(cls, v: str) -> str:
        s = (v or "").strip()
        if not s:
            raise ValueError("Trường văn bản bắt buộc không được để trống hoặc chỉ chứa khoảng trắng.")
        return s

    @field_validator("start_date")
    @classmethod
    def check_start_date(cls, v: str) -> str:
        return _validate_iso_date(v, "Ngày bắt đầu (start_date)")

    @field_validator("end_date")
    @classmethod
    def check_end_date(cls, v: str) -> str:
        return _validate_iso_date(v, "Ngày kết thúc (end_date)")

    @model_validator(mode="after")
    def check_date_order(self):
        if dt.date.fromisoformat(self.end_date) < dt.date.fromisoformat(self.start_date):
            raise ValueError("Ràng buộc thời gian không hợp lệ: Ngày kết thúc phải lớn hơn hoặc bằng Ngày bắt đầu.")
        return self


class UpdateRDProjectRequest(BaseModel):
    project_level: Optional[ProjectLevel] = None
    research_year: Optional[int] = Field(default=None, ge=2020, le=2035)
    title: str = Field(..., min_length=5, max_length=300)
    product_line: str = Field(..., min_length=3, max_length=120)
    objective_summary: str = Field(..., min_length=10, max_length=3000)
    kpi_targets: List[str] = Field(default_factory=list)
    sops: List[str] = Field(default_factory=list)
    nas_folder_id: str = Field(..., min_length=3, max_length=80)
    start_date: str
    end_date: str
    approved_budget_vnd: float = Field(..., ge=0.0, le=50_000_000_000.0)

    @field_validator("title", "product_line", "objective_summary", "nas_folder_id")
    @classmethod
    def check_not_blank(cls, v: str) -> str:
        s = (v or "").strip()
        if not s:
            raise ValueError("Trường bắt buộc không được để trống.")
        return s

    @field_validator("start_date")
    @classmethod
    def check_start_date(cls, v: str) -> str:
        return _validate_iso_date(v, "Ngày bắt đầu")

    @field_validator("end_date")
    @classmethod
    def check_end_date(cls, v: str) -> str:
        return _validate_iso_date(v, "Ngày kết thúc")

    @model_validator(mode="after")
    def check_date_order(self):
        if dt.date.fromisoformat(self.end_date) < dt.date.fromisoformat(self.start_date):
            raise ValueError("Ngày kết thúc không được nhỏ hơn Ngày bắt đầu.")
        return self


class ProjectLifecycleTransitionRequest(BaseModel):
    target_state: ResearchLifecycleState
    comment: str = Field(default="", max_length=1500)
    extended_end_date: Optional[str] = Field(default=None)

    @field_validator("extended_end_date")
    @classmethod
    def check_ext_date(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        return _validate_iso_date(str(v), "Ngày gia hạn (extended_end_date)")


class UpsertProjectMemberRequest(BaseModel):
    user_id: str = Field(..., min_length=3, max_length=40)
    member_role: str = Field(
        default="THANH_VIEN_CHINH",
        pattern="^(CHU_NHIEM|THU_KY_KH|THANH_VIEN_CHINH|KY_THUAT_VIEN)$",
    )
    task_assignment: str = Field(..., min_length=3, max_length=400)
    contribution_pct: float = Field(..., gt=0.0, le=100.0)


class UpsertProjectMilestoneRequest(BaseModel):
    title: str = Field(..., min_length=4, max_length=250)
    gate_number: int = Field(default=1, ge=0, le=5)
    due_date: str
    status: str = Field(default="PENDING", pattern="^(PENDING|IN_PROGRESS|COMPLETED)$")
    progress_pct: int = Field(default=0, ge=0, le=100)
    report_note: str = Field(default="", max_length=1500)

    @field_validator("due_date")
    @classmethod
    def check_due_date(cls, v: str) -> str:
        return _validate_iso_date(v, "Mốc thời hạn (due_date)")


class UpsertBudgetItemRequest(BaseModel):
    category: str = Field(
        default="HOA_CHAT_VAT_TU",
        pattern="^(HOA_CHAT_VAT_TU|THUE_THIET_BI_KIEM_DINH|CONG_LAO_DONG_KH|CONG_BO_SHTT_KHAC)$",
    )
    description: str = Field(..., min_length=3, max_length=400)
    allocated_vnd: float = Field(..., ge=0.0, le=50_000_000_000.0)
    spent_vnd: float = Field(default=0.0, ge=0.0, le=50_000_000_000.0)


class CreateScientificOutputRequest(BaseModel):
    output_type: str = Field(
        default="BAO_CAO_NGHIEM_THU",
        pattern="^(BAI_BAO_KHOA_HOC|SANG_CHE_GPHI|QUY_TRINH_SOP|SAN_PHAM_KIT_MAU|BAO_CAO_NGHIEM_THU)$",
    )
    title: str = Field(..., min_length=5, max_length=300)
    journal_or_code: str = Field(..., min_length=2, max_length=200)
    published_date: str
    evidence_ref: str = Field(default="", max_length=400)

    @field_validator("published_date")
    @classmethod
    def check_pub_date(cls, v: str) -> str:
        return _validate_iso_date(v, "Ngày công bố / ban hành")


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



