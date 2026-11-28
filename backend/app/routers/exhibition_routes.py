"""跨模块会展引擎路由：执行历史、进度推进、配额视图等集成接口。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.services import exhibition

exhibition_router = APIRouter(prefix="/api/exhibition", tags=["跨模块引擎"])


class HandoverSignoffPayload(BaseModel):
    supersede: bool = False


@exhibition_router.get("/{booth_no}/history")
def booth_history(booth_no: str) -> dict:
    """展位执行历史：反查指定展位从规划到交场的全部事件。"""
    result = exhibition.booth_execution_history(booth_no)
    if result.get("booth") is None:
        raise HTTPException(status_code=404, detail=f"展位 {booth_no} 不存在")
    return result


@exhibition_router.post("/{booth_no}/advance")
def advance_construction(booth_no: str) -> dict:
    """推进布展进度节点（需要提供 node_id 参数）。"""
    booth = exhibition.store.find_booth(booth_no)
    if booth is None:
        raise HTTPException(status_code=404, detail=f"展位 {booth_no} 不存在")
    return {"booth": booth, "message": "请调用 POST /api/exhibition/advance/{node_id} 指定进度节点"}


@exhibition_router.post("/advance/{node_id}")
def advance_node(node_id: int) -> dict:
    """推进指定进度节点，含 DAG 拓扑前置校验和环检测。"""
    result = exhibition.topological_advance(node_id)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


@exhibition_router.get("/quota")
def quota_overview() -> dict:
    """面积与功率配额综合结论：场馆容量、用电超载、排期冲突、DAG环检测。"""
    return exhibition.quota_summary()


@exhibition_router.get("/quota/venue/{venue_id}")
def venue_quota(venue_id: int) -> dict:
    """单个场馆的面积配额结论。"""
    result = exhibition.check_venue_capacity(venue_id)
    if not result.get("quota"):
        raise HTTPException(status_code=404, detail=result.get("reason", "场馆不存在"))
    return result


@exhibition_router.get("/quota/booth/{booth_no}")
def booth_power_quota(booth_no: str) -> dict:
    """单个展位的功率配额结论。"""
    result = exhibition.check_electrical_quota(booth_no)
    if not result.get("quota"):
        raise HTTPException(status_code=404, detail=result.get("reason", "展位不存在"))
    return result


@exhibition_router.post("/checklist/{checklist_id}/signoff")
def checklist_signoff(checklist_id: int) -> dict:
    """验收签收：巡检通过才能签收验收项。"""
    validation = exhibition.validate_checklist_signoff(checklist_id)
    if not validation["ok"]:
        raise HTTPException(status_code=400, detail=validation["reason"])

    item = exhibition.store.find("checklist", checklist_id)
    item["status"] = "已确认"
    item["pending"] = False
    return {"ok": True, "reason": "签收完成", "item": item, "validation": validation}


@exhibition_router.post("/handover/{handover_id}/confirm")
def confirm_handover(handover_id: int) -> dict:
    """交场确认：验收清单全部签收才能交场。"""
    result = exhibition.do_handover(handover_id)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


@exhibition_router.post("/change/{change_id}/issue")
def issue_change_order(change_id: int) -> dict:
    """签发变更指令：触发进度回退与重新验收传播。"""
    result = exhibition.propagate_change_order(change_id)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


# ---------- 变更影响筛选与撤回办理 ----------

@exhibition_router.get("/change/{change_id}/impact")
def change_impact(
    change_id: int,
    module: str | None = Query(default=None),
    booth_no: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
) -> dict:
    """按变更单筛选受影响明细（进度节点 + 验收项），作为撤回入口。"""
    result = exhibition.change_impact_details(
        change_id, module=module, booth_no=booth_no, keyword=keyword)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.post("/change/{change_id}/withdraw")
def withdraw_change(
    change_id: int,
    module: str | None = Query(default=None),
    booth_no: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
) -> dict:
    """提交撤回：只撤回该变更触及且仍待重办的明细，返回办理回执（含撤回号）。"""
    result = exhibition.withdraw_change(
        change_id, module=module, booth_no=booth_no, keyword=keyword)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


@exhibition_router.get("/withdrawals/by-no/{receipt_no}")
def withdrawal_by_no(receipt_no: str) -> dict:
    """按撤回号回查办理回执。"""
    result = exhibition.get_withdrawal_receipt(receipt_no)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.get("/withdrawals/by-change/{change_id}")
def withdrawals_by_change(change_id: int) -> dict:
    """从变更单查看撤回办理回执。"""
    return {
        "change_id": change_id,
        "receipts": exhibition.withdrawal_receipts_for_change(change_id),
        "count": len(exhibition.withdrawal_receipts_for_change(change_id)),
    }


@exhibition_router.get("/withdrawals/by-booth/{booth_no}")
def withdrawals_by_booth(booth_no: str) -> dict:
    """从受影响节点（展位）查看撤回办理回执。"""
    receipts = exhibition.withdrawal_receipts_for_booth(booth_no)
    return {"booth_no": booth_no, "receipts": receipts, "count": len(receipts)}


# ---------- 图纸签结回查 ----------

@exhibition_router.get("/signoffs/{signoff_no}")
def signoff_by_no(signoff_no: str) -> dict:
    """按签结编号回查图纸签结（原图签结、修订图签结均可）。"""
    signoff = exhibition.find_drawing_signoff(signoff_no)
    if signoff is None:
        raise HTTPException(status_code=404, detail=f"签结编号 {signoff_no} 不存在")
    return {
        "signoff": signoff,
        "load_qualified": exhibition.signoff_has_qualified_load(signoff),
    }


# ---------- 交场核销与吊装受理 ----------

@exhibition_router.get("/handover/{handover_id}/signoff")
def handover_signoff(handover_id: int) -> dict:
    """查看交场单的签结位置占用、已绑定签结及负荷凭据是否合格。"""
    result = exhibition.handover_signoff_status(handover_id)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.post("/handover/{handover_id}/confirm-with-signoff/{signoff_no}")
def confirm_handover_signoff(handover_id: int, signoff_no: str, payload: HandoverSignoffPayload) -> dict:
    """核销交场并绑定签结；同一签结位置冲突时需 supersede 显式接替。"""
    result = exhibition.confirm_handover_with_signoff(
        handover_id, signoff_no, supersede=payload.supersede)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


@exhibition_router.get("/construction/{node_id}/hoisting-evaluation")
def hoisting_evaluation(node_id: int) -> dict:
    """吊装受理评估：查明哪张签结可受理，缺证时给出无法办理的原因。"""
    result = exhibition.evaluate_hoisting(node_id)
    if not result["ok"]:
        # 业务性拒绝（缺证/无交场）以 200 返回结构化原因，前端据此展示无法办理说明
        return result
    return result


@exhibition_router.post("/construction/{node_id}/hoisting")
def do_hoisting(node_id: int) -> dict:
    """办理吊装：交场签结含合格吊挂点负荷凭据后推进吊装节点。"""
    result = exhibition.do_hoisting(node_id)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result



@exhibition_router.get("/conflicts")
def schedule_conflicts() -> dict:
    """运输排期冲突检测。"""
    conflicts = exhibition.detect_schedule_conflicts()
    return {"conflicts": conflicts, "count": len(conflicts)}


@exhibition_router.get("/dag/validate")
def dag_validate() -> dict:
    """DAG拓扑环检测与拓扑排序。"""
    nodes = exhibition.store.rows("construction")
    cycle = exhibition.detect_cycle(nodes)
    order = exhibition.build_dag_order(nodes) if cycle is None else []
    return {
        "cycle": cycle,
        "has_cycle": cycle is not None,
        "topological_order": order,
        "node_count": len(nodes),
    }


@exhibition_router.get("/safety/{booth_no}")
def safety_status(booth_no: str) -> dict:
    """展位安全巡检状态。"""
    return exhibition.check_safety_gate(booth_no)


# ---------- 跨模块关联查询路由 ----------

@exhibition_router.get("/booth/{booth_no}/venue")
def booth_venue(booth_no: str) -> dict:
    """展位→场馆关联查询。"""
    result = exhibition.booth_venue_info(booth_no)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.get("/exhibitor/{exhibitor_id}/booth")
def exhibitor_booth(exhibitor_id: int) -> dict:
    """参展商→展位关联查询。"""
    result = exhibition.exhibitor_booth_info(exhibitor_id)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.get("/design/{design_id}/booth")
def design_booth(design_id: int) -> dict:
    """设计→展位关联查询。"""
    result = exhibition.design_booth_info(design_id)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.get("/material/{material_id}/design")
def material_design(material_id: int) -> dict:
    """物料→设计关联查询。"""
    result = exhibition.material_design_info(material_id)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.get("/incident/{incident_id}/venue")
def incident_venue(incident_id: int) -> dict:
    """事件→场馆关联查询。"""
    result = exhibition.incident_venue_info(incident_id)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.get("/handover/{handover_id}/schedule")
def handover_schedule(handover_id: int) -> dict:
    """交场→排期关联查询。"""
    result = exhibition.handover_schedule_info(handover_id)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result


@exhibition_router.get("/booth/{booth_no}/cross-snapshot")
def cross_snapshot(booth_no: str) -> dict:
    """展位跨模块全局快照。"""
    result = exhibition.cross_module_snapshot(booth_no)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["reason"])
    return result