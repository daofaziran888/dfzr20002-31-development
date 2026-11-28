"""图纸签结领域服务：原图/修订图签结登记与吊挂点负荷凭据管理。

图纸签结可按签结编号回查；吊装受理时由会展引擎校验签结是否附带
实测合格的吊挂点负荷凭据（见 app.services.exhibition）。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class DrawingSignoffService(BaseModuleService):
    MODULE = "drawing_signoff"
    ENTITY = "图纸签结"
    OPERATION_TERM = "签结图纸"
    LIST_FIELDS = [
        "签结编号", "图纸类型", "关联展位", "图纸名称", "基础检查",
        "吊挂点负荷凭据", "负荷凭据状态", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["签结编号", "图纸类型", "关联展位", "基础检查"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签结图纸": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []
    RELATED_MODULES = ["handover", "construction"]

    def validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        booth_no = str(values.get("关联展位", "")).strip()
        if booth_no and store.find_booth(booth_no) is None:
            errors.append(f"展位 {booth_no} 不存在，请先登记展位")
        basic = str(values.get("基础检查", "")).strip()
        if basic and basic not in ("合格", "不合格"):
            errors.append("基础检查只能填写「合格」或「不合格」")
        load_status = str(values.get("负荷凭据状态", "")).strip()
        if load_status and load_status not in ("实测合格", "待实测", "缺证", ""):
            errors.append("负荷凭据状态只能为 实测合格/待实测/缺证")
        return errors

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["load_qualified_count"] = sum(
            1 for r in rows if str(r.get("负荷凭据状态", "")) == "实测合格"
        )
        base["missing_load_count"] = sum(
            1 for r in rows if str(r.get("负荷凭据状态", "")) == "缺证"
        )
        return base
