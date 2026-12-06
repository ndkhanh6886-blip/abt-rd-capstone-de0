#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Model Context Protocol (MCP) Server cho Hệ thống Trợ lý Xử lý Yêu cầu Nội bộ ABT R&D (Đề 03):
Cho phép kết nối trực tiếp bộ 5 Tools & Kho Chính sách/Tồn kho của dự án vào Claude Desktop / MCP Client
theo chuẩn giao thức Model Context Protocol, song song với Web UI & FastAPI REST Backend.
"""
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

try:
    from mcp.server.mcpserver import MCPServer as _MCPClass
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPClass

from app.db import get_conn
from app.main import ensure_db_ready
from app.tools_and_algorithms import (
    build_priority_sla_min_heap,
    tool_find_duplicate_or_related,
    tool_lookup_asset_and_grants,
    tool_search_policies,
)

mcp = _MCPClass("ABT-RD-Internal-Service-Desk-MCP")


@mcp.tool()
def mcp_search_policies(query_or_category: str = "") -> str:
    """Tra cứu 14 quy định chính sách nội bộ ISO 13485 / ISO 9001, SLA và bảo mật (POL-01..POL-14)."""
    ensure_db_ready()
    conn = get_conn()
    try:
        return json.dumps(tool_search_policies(conn, query_or_category), ensure_ascii=False, indent=2)
    finally:
        conn.close()


@mcp.tool()
def mcp_lookup_lab_assets(target_query: str = "", requester_id: str = "NV-ABT-02") -> str:
    """Tra cứu tồn kho thiết bị Lab (EQ-*), lô Enzyme (ENZ-*), phần mềm (APP-*), kho NAS (NAS-*) và quyền hiện có."""
    ensure_db_ready()
    conn = get_conn()
    try:
        return json.dumps(tool_lookup_asset_and_grants(conn, target_query, requester_id), ensure_ascii=False, indent=2)
    finally:
        conn.close()


@mcp.tool()
def mcp_check_duplicate_ticket(requester_id: str, title: str, description: str) -> str:
    """Kiểm tra ticket trùng lặp bằng thuật toán Hash Map O(1) kết hợp độ tương đồng tập từ khóa Jaccard."""
    ensure_db_ready()
    conn = get_conn()
    try:
        return json.dumps(tool_find_duplicate_or_related(conn, requester_id, title, description), ensure_ascii=False, indent=2)
    finally:
        conn.close()


@mcp.tool()
def mcp_get_sla_priority_min_heap() -> str:
    """Lấy danh sách hàng đợi xử lý yêu cầu nội bộ sắp xếp theo cấu trúc dữ liệu Min-Heap SLA O(N log N)."""
    ensure_db_ready()
    conn = get_conn()
    try:
        queue = build_priority_sla_min_heap(conn)[:20]
        return json.dumps({"open_top_20": queue}, ensure_ascii=False, indent=2)
    finally:
        conn.close()


@mcp.tool()
def mcp_list_rd_stage_gate_projects() -> str:
    """Liệt kê toàn bộ Dự án R&D mới và Cải tiến sản phẩm (ECR) cùng trạng thái Cổng Stage-Gate (Gate 0->5) tại ABT."""
    ensure_db_ready()
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM rd_projects ORDER BY project_id").fetchall()]
        return json.dumps({"rd_projects": rows}, ensure_ascii=False, indent=2)
    finally:
        conn.close()


if __name__ == "__main__":
    mcp.run()
