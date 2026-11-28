"""变更撤回回执领域服务：只读台账。

撤回回执只能由会展引擎在办理撤回时生成（withdraw_change），
每张变更单至多一份回执，撤回号全局唯一且只对应一次办理。
本服务不开放手工登记/状态动作，避免绕过撤回业务规则。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ChangeWithdrawalService(BaseModuleService):
    MODULE = "change_withdrawal"
    ENTITY = "撤回回执"
    OPERATION_TERM = "查看撤回回执"
    LIST_FIELDS = [
        "撤回号", "变更登记编号", "变更内容", "影响展位", "筛选条件",
        "恢复节点数", "恢复验收项数", "办理说明", "登记编号", "负责人", "备注说明",
    ]
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
    RELATED_MODULES = ["change_order", "construction", "checklist"]

    def create_entry(self, values: dict[str, Any]):  # type: ignore[override]
        return None, ["撤回回执由撤回办理自动生成，不支持手工登记"]

    def run_action(self, entry_id: int, action: str):  # type: ignore[override]
        return None, "撤回回执为只读台账，不支持状态动作"

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["withdrawal_count"] = len(rows)
        return base
