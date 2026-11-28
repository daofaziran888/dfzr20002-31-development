"""会展布展协作引擎：跨模块面积/功率配额校验、DAG拓扑推进、变更传播回退、
交场门禁、冲突检测和执行历史重建。

所有领域规则集中在这里，每个模块 service 通过本引擎完成跨模块校验和联动。
"""
from __future__ import annotations

import copy
from collections import deque
from typing import Any

from app.store import store


# ---------- 面积配额 ----------

def check_venue_capacity(vendor_id: int) -> dict[str, Any]:
    """校验场馆内所有展位面积之和是否超过场馆可用面积。"""
    venue = store.find("venue", vendor_id)
    if venue is None:
        return {"ok": False, "reason": f"场馆 {vendor_id} 不存在", "quota": {}}

    try:
        venue_area = float(str(venue.get("可用面积", "0")).replace("平米", "").replace("㎡", "").strip())
    except (ValueError, AttributeError):
        return {"ok": False, "reason": "场馆可用面积字段无法解析", "quota": {}}

    all_booths = store.rows("booth")
    booth_areas: list[dict[str, Any]] = []
    total_booth_area = 0.0
    for booth in all_booths:
        booth_venue = str(booth.get("所属区域", ""))
        if booth_venue == str(venue.get("场馆名称", "")):
            try:
                area_text = str(booth.get("面积尺寸", "0")).replace("平米", "").replace("㎡", "").strip()
                area = float(area_text)
            except (ValueError, AttributeError):
                area = 0.0
            total_booth_area += area
            booth_areas.append({
                "booth_no": booth.get("展位编号", ""),
                "area": area,
                "status": booth.get("status", ""),
            })

    ok = total_booth_area <= venue_area
    return {
        "ok": ok,
        "reason": "" if ok else f"展位总面积 {total_booth_area}㎡ 超过场馆可用面积 {venue_area}㎡",
        "quota": {
            "venue_area": venue_area,
            "total_booth_area": total_booth_area,
            "remaining": venue_area - total_booth_area,
            "booths": booth_areas,
        },
    }


# ---------- 功率配额 ----------

def check_electrical_quota(booth_no: str) -> dict[str, Any]:
    """校验展位用电回路额定功率之和是否超过展位分配的设计负荷。"""
    booth = store.find_booth(booth_no)
    if booth is None:
        return {"ok": False, "reason": f"展位 {booth_no} 不存在", "quota": {}}

    designs = store.rows("design")
    design_load = 0.0
    for design in designs:
        d_booth = str(design.get("备注说明", ""))
        if d_booth == booth_no:
            try:
                design_load = float(str(design.get("用电负荷", "0")).replace("kW", "").strip())
            except (ValueError, AttributeError):
                design_load = 0.0
            break

    circuits = store.booth_electrical(booth_no)
    total_power = 0.0
    circuit_details: list[dict[str, Any]] = []
    for circuit in circuits:
        try:
            power = float(str(circuit.get("额定功率", "0")).replace("kW", "").replace("W", "").strip())
        except (ValueError, AttributeError):
            power = 0.0
        total_power += power
        circuit_details.append({
            "circuit_id": circuit.get("回路编号", ""),
            "power": power,
            "status": circuit.get("status", ""),
        })

    ok = True
    reason = ""
    if design_load > 0 and total_power > design_load:
        ok = False
        reason = f"用电回路总功率 {total_power}kW 超过展位 {booth_no} 的设计负荷 {design_load}kW"

    return {
        "ok": ok,
        "reason": reason,
        "quota": {
            "booth_no": booth_no,
            "design_load": design_load,
            "total_circuit_power": total_power,
            "over_draw": total_power - design_load if total_power > design_load else 0,
            "circuits": circuit_details,
        },
    }


# ---------- DAG 拓扑推进 ----------

def detect_cycle(nodes: list[dict[str, Any]]) -> list[str] | None:
    """检测前置节点依赖图中是否存在环，有环返回环上节点名称列表。"""
    name_to_id: dict[str, int] = {}
    for node in nodes:
        name = str(node.get("节点名称", ""))
        if name:
            name_to_id[name] = int(node.get("id", 0))

    graph: dict[str, list[str]] = {}
    for node in nodes:
        name = str(node.get("节点名称", ""))
        if not name:
            continue
        pred_text = str(node.get("前置节点", "")).strip()
        preds = [p.strip() for p in pred_text.split(",") if p.strip()]
        graph[name] = preds

    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = {name: WHITE for name in graph}
    parent: dict[str, str | None] = {name: None for name in graph}

    def dfs(u: str) -> bool:
        color[u] = GRAY
        for v in graph.get(u, []):
            if v not in color:
                color[v] = WHITE
                parent[v] = u
                if dfs(v):
                    return True
            elif color.get(v) == GRAY:
                return True
        color[u] = BLACK
        return False

    for node_name in graph:
        if color.get(node_name) == WHITE:
            if dfs(node_name):
                # Find cycle by traversing back
                return [node_name]
    return None


def build_dag_order(nodes: list[dict[str, Any]]) -> list[str]:
    """返回拓扑排序后的节点名称列表。"""
    name_to_node: dict[str, dict[str, Any]] = {}
    for node in nodes:
        name = str(node.get("节点名称", ""))
        if name:
            name_to_node[name] = node

    pred_counts: dict[str, int] = {}
    successors: dict[str, list[str]] = {}
    for node in nodes:
        name = str(node.get("节点名称", ""))
        if not name:
            continue
        pred_text = str(node.get("前置节点", "")).strip()
        preds = [p.strip() for p in pred_text.split(",") if p.strip()]
        pred_counts[name] = len(preds)
        for pred in preds:
            successors.setdefault(pred, []).append(name)

    queue: deque[str] = deque()
    for name in name_to_node:
        if pred_counts.get(name, 0) == 0:
            queue.append(name)

    result: list[str] = []
    while queue:
        current = queue.popleft()
        result.append(current)
        for succ in successors.get(current, []):
            pred_counts[succ] -= 1
            if pred_counts[succ] == 0:
                queue.append(succ)

    return result


def validate_dag_advance(node_id: int) -> dict[str, Any]:
    """检查进度节点是否可以推进（所有前置节点必须已完成）。"""
    node = store.find("construction", node_id)
    if node is None:
        return {"ok": False, "reason": f"进度节点 {node_id} 不存在"}

    all_nodes = store.rows("construction")
    dag_order = build_dag_order(all_nodes)

    node_name = str(node.get("节点名称", ""))
    pred_text = str(node.get("前置节点", "")).strip()
    preds = [p.strip() for p in pred_text.split(",") if p.strip()]

    # 检测环
    cycle = detect_cycle(all_nodes)
    if cycle:
        return {"ok": False, "reason": f"前置依赖存在环：{cycle}", "cycle": cycle}

    # 检查每个前置节点是否已确认
    unfinished_preds: list[str] = []
    for pred_name in preds:
        pred_node = None
        for n in all_nodes:
            if str(n.get("节点名称", "")) == pred_name:
                pred_node = n
                break
        if pred_node and pred_node.get("status") != "已确认":
            unfinished_preds.append(pred_name)

    if unfinished_preds:
        return {
            "ok": False,
            "reason": f"前置节点未完成：{'、'.join(unfinished_preds)}，不能跳过前置节点",
            "unfinished_predecessors": unfinished_preds,
        }

    return {
        "ok": True,
        "reason": "前置条件已满足",
        "node": node_name,
        "predecessors": preds,
        "dag_order": dag_order,
    }


def topological_advance(node_id: int) -> dict[str, Any]:
    """推进进度节点（含 DAG 前置校验）。"""
    validation = validate_dag_advance(node_id)
    if not validation["ok"]:
        return validation

    node = store.find("construction", node_id)
    before_state = copy.deepcopy(node)
    node["status"] = "已确认"
    node["pending"] = False
    node["完成日期"] = validation.get("timestamp", "")

    store.event_log.record(
        module="construction",
        entry_id=node_id,
        action="拓扑推进",
        before=before_state,
        after=copy.deepcopy(node),
        extra={"node_name": node.get("节点名称", ""), "dag_order": validation.get("dag_order", [])},
    )
    return {"ok": True, "reason": f"节点 {node.get('节点名称', '')} 已推进", "node": node, "validation": validation}


# ---------- 安全巡检门禁 ----------

def check_safety_gate(booth_no: str) -> dict[str, Any]:
    """检查展位安全巡检是否全部通过（所有巡检记录状态为已确认）。"""
    inspections = store.booth_safety(booth_no)
    failed: list[dict[str, Any]] = []
    for insp in inspections:
        if insp.get("status") != "已确认":
            failed.append({
                "id": insp.get("id"),
                "point": insp.get("检查点位", ""),
                "level": insp.get("隐患等级", ""),
                "status": insp.get("status", ""),
            })

    return {
        "ok": len(failed) == 0,
        "reason": "" if len(failed) == 0 else f"展位 {booth_no} 有 {len(failed)} 条巡检未通过",
        "total_inspections": len(inspections),
        "failed_inspections": failed,
    }


# ---------- 验收签收门禁 ----------

def validate_checklist_signoff(checklist_id: int) -> dict[str, Any]:
    """验收签收前检查：安全巡检未通过时对应验收项不可签收。"""
    item = store.find("checklist", checklist_id)
    if item is None:
        return {"ok": False, "reason": f"验收项 {checklist_id} 不存在"}

    booth_no = str(item.get("负责班组", ""))
    safety_result = check_safety_gate(booth_no)
    if not safety_result["ok"]:
        return {
            "ok": False,
            "reason": f"展位 {booth_no} 安全巡检未通过，验收项「{item.get('验收条目', '')}」不可签收",
            "safety_check": safety_result,
        }

    return {"ok": True, "reason": "巡检已通过，可以签收", "item": item, "safety_check": safety_result}


# ---------- 交场门禁 ----------

def validate_handover(handover_id: int) -> dict[str, Any]:
    """交场确认必须消费验收清单的完整结论，未签收的验收项导致交场被拒。"""
    handover = store.find("handover", handover_id)
    if handover is None:
        return {"ok": False, "reason": f"交场单 {handover_id} 不存在"}

    booth_no = str(handover.get("遗留事项", ""))
    checklist_items = store.booth_checklist(booth_no)
    unsigned: list[dict[str, Any]] = []
    for item in checklist_items:
        if item.get("status") != "已确认":
            unsigned.append({
                "id": item.get("id"),
                "item": item.get("验收条目", ""),
                "status": item.get("status", ""),
            })

    if unsigned:
        return {
            "ok": False,
            "reason": f"展位 {booth_no} 有 {len(unsigned)} 条验收项未签收，交场被拒绝",
            "unsigned_items": unsigned,
            "checklist_total": len(checklist_items),
        }

    return {
        "ok": True,
        "reason": "验收清单全部签收，可以交场",
        "handover": handover,
        "checklist_total": len(checklist_items),
    }


def do_handover(handover_id: int) -> dict[str, Any]:
    """执行交场确认（含验收门禁校验）。"""
    validation = validate_handover(handover_id)
    if not validation["ok"]:
        return validation

    handover = store.find("handover", handover_id)
    before_state = copy.deepcopy(handover)
    handover["status"] = "已确认"
    handover["pending"] = False

    booth_no = str(handover.get("遗留事项", ""))
    store.event_log.record(
        module="handover",
        entry_id=handover_id,
        action="完成交场",
        before=before_state,
        after=copy.deepcopy(handover),
        extra={"booth_no": booth_no, "checklist_validated": True,
                "checklist_total": validation.get("checklist_total", 0)},
    )
    return {"ok": True, "reason": "交场完成", "handover": handover, "validation": validation}


# ---------- 变更传播与回退 ----------

def propagate_change_order(change_id: int) -> dict[str, Any]:
    """签发变更指令后，受影响展位的进度节点回到'待确认'并需要重新验收。"""
    change = store.find("change_order", change_id)
    if change is None:
        return {"ok": False, "reason": f"变更单 {change_id} 不存在"}

    booth_no_list = str(change.get("影响展位", "")).split(",")
    booth_no_list = [b.strip() for b in booth_no_list if b.strip()]
    affected_nodes: list[dict[str, Any]] = []
    affected_checklists: list[dict[str, Any]] = []

    for booth_no in booth_no_list:
        # 回退进度节点，并打上变更标记，撤回时只回退该变更曾经触及的记录
        construction_nodes = store.rows("construction")
        for node in construction_nodes:
            node_booth = str(node.get("备注说明", ""))
            if booth_no in node_booth and node.get("status") == "已确认":
                node["status"] = "待确认"
                node["pending"] = True
                node["abnormal"] = True
                node["关联变更"] = change_id
                node["撤回状态"] = "变更回退待重办"
                affected_nodes.append({"id": node.get("id"), "name": node.get("节点名称", "")})

        # 标记验收项需重新验收，同样打上变更标记
        checklist_items = store.rows("checklist")
        for item in checklist_items:
            if str(item.get("负责班组", "")) == booth_no and item.get("status") == "已确认":
                item["status"] = "待确认"
                item["pending"] = True
                item["abnormal"] = True
                item["关联变更"] = change_id
                item["撤回状态"] = "变更回退待重办"
                affected_checklists.append({"id": item.get("id"), "item": item.get("验收条目", "")})

    before_state = copy.deepcopy(change)
    change["status"] = "已确认"
    change["pending"] = False

    store.event_log.record(
        module="change_order",
        entry_id=change_id,
        action="签发变更-传播回退",
        before=before_state,
        after=copy.deepcopy(change),
        extra={
            "affected_booths": booth_no_list,
            "reverted_nodes": len(affected_nodes),
            "reverted_checklists": len(affected_checklists),
        },
    )
    store.rebuild_indices()

    return {
        "ok": True,
        "reason": f"变更已签发，{len(affected_nodes)} 个进度节点和 {len(affected_checklists)} 条验收项已回退",
        "affected_booths": booth_no_list,
        "affected_nodes": affected_nodes,
        "affected_checklists": affected_checklists,
    }


# ---------- 变更影响筛选与撤回办理 ----------

def _row_touched_by_change(row: dict[str, Any], change_id: int) -> bool:
    """判断一条明细是否被指定变更单触及（以传播时落下的变更标记为准）。"""
    return str(row.get("关联变更", "")) == str(change_id)


def _row_in_reverted_state(row: dict[str, Any]) -> bool:
    """仍处于变更回退待重办状态、尚未被人工重新办理的明细。"""
    return row.get("status") == "待确认" and bool(row.get("撤回状态"))


def _booth_no_from_text(text: str) -> str:
    """从备注说明等自由文本中识别所属展位编号。"""
    for booth in store.rows("booth"):
        booth_no = str(booth.get("展位编号", ""))
        if booth_no and booth_no in str(text):
            return booth_no
    return ""


def _keyword_hit(row: dict[str, Any], keyword: str, fields: list[str]) -> bool:
    needle = keyword.casefold()
    return any(needle in str(row.get(field, "")).casefold() for field in fields)


def change_impact_details(
    change_id: int,
    *,
    module: str | None = None,
    booth_no: str | None = None,
    keyword: str | None = None,
) -> dict[str, Any]:
    """按变更单筛选受影响明细（搭建进度节点 + 验收清单项）。

    只返回该变更曾经触及（带关联变更标记）的记录，可再按模块、展位、关键词收窄。
    """
    change = store.find("change_order", change_id)
    if change is None:
        return {"ok": False, "reason": f"变更单 {change_id} 不存在",
                "nodes": [], "checklists": []}

    node_fields = ["节点名称", "登记编号", "备注说明", "撤回状态"]
    item_fields = ["验收条目", "登记编号", "备注说明", "撤回状态"]

    nodes: list[dict[str, Any]] = []
    if module in (None, "", "construction"):
        for row in store.rows("construction"):
            if not _row_touched_by_change(row, change_id):
                continue
            row_booth = _booth_no_from_text(row.get("备注说明", ""))
            if booth_no and row_booth != booth_no:
                continue
            if keyword and not _keyword_hit(row, keyword, node_fields):
                continue
            nodes.append(row)

    checklists: list[dict[str, Any]] = []
    if module in (None, "", "checklist"):
        for row in store.rows("checklist"):
            if not _row_touched_by_change(row, change_id):
                continue
            row_booth = str(row.get("负责班组", ""))
            if booth_no and row_booth != booth_no:
                continue
            if keyword and not _keyword_hit(row, keyword, item_fields):
                continue
            checklists.append(row)

    booths = [b.strip() for b in str(change.get("影响展位", "")).split(",") if b.strip()]
    return {
        "ok": True,
        "change_id": change_id,
        "change_no": change.get("登记编号", ""),
        "affected_booths": booths,
        "filters": {"module": module or "", "booth_no": booth_no or "", "keyword": keyword or ""},
        "nodes": nodes,
        "checklists": checklists,
        "total": len(nodes) + len(checklists),
    }


def _withdrawal_receipts() -> list[dict[str, Any]]:
    return store.rows("change_withdrawal")


def _existing_withdrawal(change_id: int) -> dict[str, Any] | None:
    """旧撤回号只对应一次办理：一张变更单最多只有一份撤回回执。"""
    for receipt in _withdrawal_receipts():
        if int(receipt.get("变更单id", 0)) == change_id:
            return receipt
    return None


def withdraw_change(
    change_id: int,
    *,
    module: str | None = None,
    booth_no: str | None = None,
    keyword: str | None = None,
) -> dict[str, Any]:
    """提交变更撤回：只撤回该变更曾经触及、且仍处于回退待重办状态的明细。

    生成一份带唯一撤回号的办理回执；重复提交直接回退原回执，不再二次办理。
    """
    change = store.find("change_order", change_id)
    if change is None:
        return {"ok": False, "reason": f"变更单 {change_id} 不存在"}

    existing = _existing_withdrawal(change_id)
    if existing is not None:
        return {
            "ok": True,
            "idempotent": True,
            "reason": f"该变更已办理撤回，撤回号 {existing.get('撤回号', '')} 只对应一次办理",
            "receipt": existing,
            "receipt_no": existing.get("撤回号", ""),
            "restored_nodes": existing.get("恢复节点", []),
            "restored_checklists": existing.get("恢复验收项", []),
            "already_handled": [],
        }

    if change.get("status") != "已确认":
        return {"ok": False, "reason": f"变更单当前状态为「{change.get('status', '')}」，仅已签发变更可撤回"}

    impact = change_impact_details(change_id, module=module, booth_no=booth_no, keyword=keyword)
    candidates = list(impact["nodes"]) + list(impact["checklists"])
    if not candidates:
        return {"ok": False, "reason": "筛选条件下没有该变更触及的受影响明细，无可撤回记录"}

    restored_nodes: list[dict[str, Any]] = []
    restored_checklists: list[dict[str, Any]] = []
    already_handled: list[dict[str, Any]] = []

    for row in impact["nodes"]:
        before = copy.deepcopy(row)
        if not _row_in_reverted_state(row):
            already_handled.append({"module": "construction", "id": row.get("id"),
                                    "name": row.get("节点名称", ""), "status": row.get("status", "")})
            continue
        row["status"] = "已确认"
        row["pending"] = False
        row["abnormal"] = False
        row.pop("关联变更", None)
        row.pop("撤回状态", None)
        restored_nodes.append({"id": row.get("id"), "name": row.get("节点名称", "")})
        store.event_log.record(
            module="construction", entry_id=int(row.get("id", 0)), action="撤回变更-恢复办理",
            before=before, after=copy.deepcopy(row),
            extra={"booth_no": _booth_no_from_text(row.get("备注说明", "")),
                   "change_id": change_id},
        )

    for row in impact["checklists"]:
        before = copy.deepcopy(row)
        if not _row_in_reverted_state(row):
            already_handled.append({"module": "checklist", "id": row.get("id"),
                                    "name": row.get("验收条目", ""), "status": row.get("status", "")})
            continue
        row["status"] = "已确认"
        row["pending"] = False
        row["abnormal"] = False
        row.pop("关联变更", None)
        row.pop("撤回状态", None)
        restored_checklists.append({"id": row.get("id"), "item": row.get("验收条目", "")})
        store.event_log.record(
            module="checklist", entry_id=int(row.get("id", 0)), action="撤回变更-恢复办理",
            before=before, after=copy.deepcopy(row),
            extra={"booth_no": str(row.get("负责班组", "")), "change_id": change_id},
        )

    if not restored_nodes and not restored_checklists:
        return {"ok": False, "reason": "受影响明细均已重新办理，无需再撤回"}

    before_change = copy.deepcopy(change)
    change["status"] = "已撤回"
    change["pending"] = False
    change["abnormal"] = False

    receipt_no = f"WITH-{len(_withdrawal_receipts()) + 1:04d}"
    receipt = {
        "id": store.next_id("change_withdrawal"),
        "status": "已确认",
        "pending": False,
        "abnormal": False,
        "撤回号": receipt_no,
        "变更单id": change_id,
        "变更登记编号": change.get("登记编号", ""),
        "变更内容": change.get("变更内容", ""),
        "影响展位": change.get("影响展位", ""),
        "筛选条件": impact["filters"],
        "恢复节点": restored_nodes,
        "恢复验收项": restored_checklists,
        "已重办跳过": already_handled,
        "恢复节点数": len(restored_nodes),
        "恢复验收项数": len(restored_checklists),
        "办理说明": "仅撤回该变更曾经触及且仍待重办的记录，未被牵连的明细照常办理",
        "登记编号": receipt_no,
        "负责人": change.get("负责人", ""),
        "生效版本": "v1.0",
        "备注说明": f"撤回号{receipt_no}只对应一次办理",
    }
    _withdrawal_receipts().append(receipt)

    store.event_log.record(
        module="change_order", entry_id=change_id, action="撤回变更",
        before=before_change, after=copy.deepcopy(change),
        extra={"receipt_no": receipt_no,
               "restored_nodes": len(restored_nodes),
               "restored_checklists": len(restored_checklists),
               "booth_no": change.get("影响展位", "")},
    )
    store.event_log.record(
        module="change_withdrawal", entry_id=int(receipt["id"]), action="生成撤回回执",
        after=copy.deepcopy(receipt),
        extra={"receipt_no": receipt_no, "change_id": change_id,
               "booth_no": change.get("影响展位", "")},
    )
    store.rebuild_indices()

    return {
        "ok": True,
        "idempotent": False,
        "reason": (f"撤回完成，撤回号 {receipt_no}：恢复 {len(restored_nodes)} 个进度节点、"
                   f"{len(restored_checklists)} 条验收项"),
        "receipt": receipt,
        "receipt_no": receipt_no,
        "restored_nodes": restored_nodes,
        "restored_checklists": restored_checklists,
        "already_handled": already_handled,
    }


def get_withdrawal_receipt(receipt_no: str) -> dict[str, Any]:
    """按撤回号回查办理回执。"""
    for receipt in _withdrawal_receipts():
        if str(receipt.get("撤回号", "")) == receipt_no:
            return {"ok": True, "receipt": receipt}
    return {"ok": False, "reason": f"撤回号 {receipt_no} 不存在"}


def withdrawal_receipts_for_change(change_id: int) -> list[dict[str, Any]]:
    """从变更单查看撤回办理回执。"""
    return [r for r in _withdrawal_receipts() if int(r.get("变更单id", 0)) == change_id]


def withdrawal_receipts_for_booth(booth_no: str) -> list[dict[str, Any]]:
    """从受影响节点（展位）查看撤回办理回执。"""
    return [r for r in _withdrawal_receipts()
            if booth_no in str(r.get("影响展位", ""))]


# ---------- 图纸签结回查 ----------

def find_drawing_signoff(signoff_no: str) -> dict[str, Any] | None:
    """按签结编号回查图纸签结（原图/修订图均可）。"""
    for signoff in store.rows("drawing_signoff"):
        if str(signoff.get("签结编号", "")) == signoff_no:
            return signoff
    return None


def signoff_has_qualified_load(signoff: dict[str, Any]) -> bool:
    """吊装受理条件：基础检查合格，且吊挂点负荷凭据已实测合格。"""
    basic_ok = str(signoff.get("基础检查", "")) == "合格"
    load_ok = str(signoff.get("负荷凭据状态", "")) == "实测合格" and bool(
        str(signoff.get("吊挂点负荷凭据", "")).strip()) and str(
        signoff.get("吊挂点负荷凭据", "")).strip() != "无"
    return basic_ok and load_ok


# ---------- 交场核销与签结唯一位置冲突 ----------

def handover_signoff_status(handover_id: int) -> dict[str, Any]:
    """查看交场单占用的签结位置与已绑定签结。"""
    handover = store.find("handover", handover_id)
    if handover is None:
        return {"ok": False, "reason": f"交场单 {handover_id} 不存在"}
    signoff_no = str(handover.get("关联签结编号", ""))
    signoff = find_drawing_signoff(signoff_no) if signoff_no else None
    slot = str(handover.get("签结槽位", "")) or handover.get("登记编号", "")
    competitors: list[dict[str, Any]] = []
    for other in store.rows("handover"):
        if int(other.get("id", 0)) == handover_id:
            continue
        other_slot = str(other.get("签结槽位", "")) or other.get("登记编号", "")
        if slot and other_slot == slot and str(other.get("关联签结编号", "")):
            competitors.append({
                "handover_id": other.get("id"),
                "handover_no": other.get("登记编号", ""),
                "signoff_no": other.get("关联签结编号", ""),
            })
    return {
        "ok": True,
        "handover_id": handover_id,
        "slot": slot,
        "bound_signoff_no": signoff_no,
        "signoff": signoff,
        "load_qualified": signoff_has_qualified_load(signoff) if signoff else False,
        "slot_competitors": competitors,
    }


def confirm_handover_with_signoff(
    handover_id: int, signoff_no: str, *, supersede: bool = False
) -> dict[str, Any]:
    """交场核销并绑定一份图纸签结。

    同一签结位置只允许一份签结：位置已被另一份签结占用时默认拒绝并说明冲突，
    supersede=True 时由新签结接替位置（旧签结解绑，两份签结仍可按编号回查）。
    """
    handover = store.find("handover", handover_id)
    if handover is None:
        return {"ok": False, "reason": f"交场单 {handover_id} 不存在"}
    signoff = find_drawing_signoff(signoff_no)
    if signoff is None:
        return {"ok": False, "reason": f"签结编号 {signoff_no} 不存在，无法核销交场"}

    booth_no = str(handover.get("遗留事项", ""))
    if str(signoff.get("关联展位", "")) != booth_no:
        return {"ok": False,
                "reason": f"签结 {signoff_no} 归属展位 {signoff.get('关联展位', '')}，"
                          f"与交场展位 {booth_no} 不一致"}

    gate = validate_handover(handover_id)
    if not gate["ok"]:
        return {"ok": False, "reason": gate["reason"], "unsigned_items": gate.get("unsigned_items", [])}

    current_no = str(handover.get("关联签结编号", ""))
    if current_no == signoff_no and handover.get("status") == "已确认":
        return {"ok": True, "idempotent": True,
                "reason": f"交场已核销并绑定签结 {signoff_no}",
                "handover": handover, "signoff": signoff, "conflict_resolved": False}

    slot = str(handover.get("签结槽位", "")) or handover.get("登记编号", "")
    # 同一交场唯一签结位置只允许一份签结：
    # 扫描同样占用该槽位、且已绑定其他签结的其他交场单。
    occupant: dict[str, Any] | None = None
    for other in store.rows("handover"):
        if int(other.get("id", 0)) == handover_id:
            continue
        other_slot = str(other.get("签结槽位", "")) or other.get("登记编号", "")
        other_no = str(other.get("关联签结编号", ""))
        if slot and other_slot == slot and other_no and other_no != signoff_no:
            occupant = other
            break

    # 本交场已绑另一份签结（同一槽位内的再次签结）同样构成冲突
    if occupant is None and current_no and current_no != signoff_no:
        occupant = handover

    conflict_resolved = False
    if occupant is not None:
        if not supersede:
            return {
                "ok": False,
                "reason": (f"签结位置「{slot}」已被 {occupant.get('登记编号', '')} 占用的"
                           f"签结 {occupant.get('关联签结编号', '')} 受理，"
                           f"新签结 {signoff_no} 无法在同一位置重复签结；"
                           "如确认接替，请显式声明 supersede"),
                "conflict": True,
                "slot": slot,
                "existing_signoff_no": occupant.get("关联签结编号", ""),
                "incoming_signoff_no": signoff_no,
            }
        if int(occupant.get("id", 0)) != handover_id:
            before = copy.deepcopy(occupant)
            occupant["关联签结编号"] = ""
            store.event_log.record(
                module="handover", entry_id=int(occupant.get("id", 0)), action="签结位置被接替",
                before=before, after=copy.deepcopy(occupant),
                extra={"slot": slot, "replaced_by": signoff_no, "booth_no": booth_no},
            )
        conflict_resolved = True

    before_handover = copy.deepcopy(handover)
    handover["关联签结编号"] = signoff_no
    handover["status"] = "已确认"
    handover["pending"] = False

    store.event_log.record(
        module="handover", entry_id=handover_id, action="核销交场-绑定签结",
        before=before_handover, after=copy.deepcopy(handover),
        extra={"booth_no": booth_no, "slot": slot, "signoff_no": signoff_no,
               "load_qualified": signoff_has_qualified_load(signoff)},
    )
    store.rebuild_indices()

    return {
        "ok": True,
        "reason": f"交场已核销，签结位置「{slot}」绑定签结 {signoff_no}",
        "handover": handover,
        "signoff": signoff,
        "conflict_resolved": conflict_resolved,
        "load_qualified": signoff_has_qualified_load(signoff),
    }


# ---------- 桁架吊装受理（签结负荷凭据门禁） ----------

def evaluate_hoisting(node_id: int) -> dict[str, Any]:
    """评估吊装节点能否办理：交场采用的签结自身必须含实测合格的吊挂点负荷凭据。"""
    node = store.find("construction", node_id)
    if node is None:
        return {"ok": False, "reason": f"进度节点 {node_id} 不存在"}
    if "吊装" not in str(node.get("节点名称", "")):
        return {"ok": False, "reason": f"节点「{node.get('节点名称', '')}」不是吊装节点，不适用吊装受理"}

    booth_no = _booth_no_from_text(node.get("备注说明", ""))
    candidates: list[dict[str, Any]] = []
    for handover in store.booth_handover(booth_no):
        signoff_no = str(handover.get("关联签结编号", ""))
        if handover.get("status") != "已确认" or not signoff_no:
            continue
        signoff = find_drawing_signoff(signoff_no)
        if signoff is None:
            continue
        qualified = signoff_has_qualified_load(signoff)
        candidates.append({
            "handover_id": handover.get("id"),
            "handover_no": handover.get("登记编号", ""),
            "slot": str(handover.get("签结槽位", "")) or handover.get("登记编号", ""),
            "signoff_no": signoff_no,
            "drawing_type": signoff.get("图纸类型", ""),
            "basic_check": signoff.get("基础检查", ""),
            "load_status": signoff.get("负荷凭据状态", ""),
            "load_certificate": signoff.get("吊挂点负荷凭据", ""),
            "qualified": qualified,
        })

    if not candidates:
        return {
            "ok": False,
            "reason": f"展位 {booth_no} 尚无已核销且关联签结的交场，吊装请求无法受理",
            "node": node, "booth_no": booth_no, "candidates": [], "eligible": [],
        }

    eligible = [c for c in candidates if c["qualified"]]
    if not eligible:
        detail = "；".join(
            f"签结 {c['signoff_no']}（{c['drawing_type']}）基础检查{c['basic_check']}，"
            f"吊挂点负荷凭据状态为「{c['load_status']}」" for c in candidates
        )
        return {
            "ok": False,
            "reason": (f"关联交场采用的签结均缺少实测合格的吊挂点负荷凭据，无法办理吊装：{detail}"),
            "node": node, "booth_no": booth_no, "candidates": candidates, "eligible": [],
        }

    # 唯一签结位置优先；否则取第一份合格签结
    accepted = next((c for c in eligible if c["slot"]), eligible[0])
    return {
        "ok": True,
        "reason": f"签结 {accepted['signoff_no']} 含实测合格的吊挂点负荷凭据，可受理吊装",
        "node": node,
        "booth_no": booth_no,
        "candidates": candidates,
        "eligible": eligible,
        "accepted_signoff_no": accepted["signoff_no"],
        "accepted": accepted,
    }


def do_hoisting(node_id: int) -> dict[str, Any]:
    """办理吊装：通过凭据门禁后推进吊装节点，并记录所依据的签结编号。"""
    evaluation = evaluate_hoisting(node_id)
    if not evaluation["ok"]:
        return evaluation

    node = store.find("construction", node_id)
    before = copy.deepcopy(node)
    accepted_no = evaluation["accepted_signoff_no"]
    node["status"] = "已确认"
    node["pending"] = False
    node["abnormal"] = False
    node["关联签结编号"] = accepted_no

    store.event_log.record(
        module="construction", entry_id=node_id, action="办理吊装",
        before=before, after=copy.deepcopy(node),
        extra={"booth_no": evaluation["booth_no"], "signoff_no": accepted_no,
               "node_name": node.get("节点名称", "")},
    )
    store.rebuild_indices()

    return {
        "ok": True,
        "reason": f"吊装节点「{node.get('节点名称', '')}」已办理，依据签结 {accepted_no}",
        "node": node,
        "accepted_signoff_no": accepted_no,
        "evaluation": evaluation,
    }


# ---------- 展品运输排期冲突检测 ----------

def detect_schedule_conflicts() -> list[dict[str, Any]]:
    """检测展品运输预计到达晚于布展起始时的排期冲突。"""
    transports = store.rows("transport")
    schedules = store.rows("schedule")
    conflicts: list[dict[str, Any]] = []

    for transport in transports:
        if transport.get("status") != "已确认":
            continue
        arrival = str(transport.get("预计到达", ""))
        for schedule in schedules:
            if schedule.get("status") != "已确认":
                continue
            setup_start = str(schedule.get("布展起始", ""))
            if arrival and setup_start and arrival > setup_start:
                conflicts.append({
                    "transport_id": transport.get("id"),
                    "exhibit": transport.get("展品名称", ""),
                    "arrival": arrival,
                    "schedule_id": schedule.get("id"),
                    "event": schedule.get("活动名称", ""),
                    "setup_start": setup_start,
                    "conflict": f"展品 {transport.get('展品名称', '')} 预计到达 {arrival} 晚于布展起始 {setup_start}",
                })

    return conflicts


# ---------- 执行历史重建 ----------

def booth_execution_history(booth_no: str) -> dict[str, Any]:
    """从事件日志中重建展位的完整执行历史。"""
    booth = store.find_booth(booth_no)
    events = store.event_log.for_booth(booth_no)

    # 也可能包含 booth 自身的事件
    for event in store.event_log.for_module("booth"):
        after = event.get("after") or {}
        if after.get("展位编号") == booth_no:
            if event not in events:
                events.append(event)

    events.sort(key=lambda e: e["timestamp"])

    # 汇总当前状态
    design = None
    for d in store.rows("design"):
        if str(d.get("备注说明", "")) == booth_no:
            design = d
            break

    return {
        "booth_no": booth_no,
        "booth": booth,
        "design": design,
        "events": events,
        "event_count": len(events),
        "current_safety": check_safety_gate(booth_no),
        "current_electrical": check_electrical_quota(booth_no),
        "schedule_conflicts": [c for c in detect_schedule_conflicts()
                                if booth_no in str(c)],
    }


# ---------- 幂等请求识别 ----------

def ensure_idempotent(module: str, entry_id: int, action: str) -> dict[str, Any]:
    """检查请求是否已经处理过（基于事件日志），返回已处理结果或 None。"""
    for event in reversed(store.event_log.for_module(module, entry_id)):
        if event["action"] == action:
            after = event.get("after")
            if after:
                return {"idempotent": True, "cached_result": after, "event_id": event["id"]}
    return {"idempotent": False}


# ---------- 配额综合视图 ----------

# ---------- 跨模块关联查询 ----------

def booth_venue_info(booth_no: str) -> dict[str, Any]:
    """查找展位所属的场馆信息（展位→场馆）。"""
    booth = store.find_booth(booth_no)
    if booth is None:
        return {"ok": False, "reason": f"展位 {booth_no} 不存在"}
    venue_name = str(booth.get("所属区域", ""))
    for venue in store.rows("venue"):
        if str(venue.get("场馆名称", "")) == venue_name:
            return {"ok": True, "booth": booth, "venue": venue, "venue_name": venue_name}
    return {"ok": False, "reason": f"展位 {booth_no} 的场馆 {venue_name} 不存在", "booth": booth}


def exhibitor_booth_info(exhibitor_id: int) -> dict[str, Any]:
    """查找参展商关联的展位信息（参展商→展位）。"""
    exhibitor = store.find("exhibitor", exhibitor_id)
    if exhibitor is None:
        return {"ok": False, "reason": f"参展商 {exhibitor_id} 不存在"}
    remark = str(exhibitor.get("备注说明", ""))
    booth = store.find_booth(remark) if remark else None
    return {
        "ok": True,
        "exhibitor": exhibitor,
        "booth": booth,
        "booth_no": remark,
        "linked": booth is not None,
    }


def design_booth_info(design_id: int) -> dict[str, Any]:
    """查找设计方案对应的展位信息（设计→展位）。"""
    design = store.find("design", design_id)
    if design is None:
        return {"ok": False, "reason": f"设计方案 {design_id} 不存在"}
    remark = str(design.get("备注说明", ""))
    booth = store.find_booth(remark) if remark else None
    return {
        "ok": True,
        "design": design,
        "booth": booth,
        "booth_no": remark,
        "linked": booth is not None,
    }


def material_design_info(material_id: int) -> dict[str, Any]:
    """查找物料对应的设计方案信息（物料→设计）。"""
    material = store.find("material", material_id)
    if material is None:
        return {"ok": False, "reason": f"物料 {material_id} 不存在"}
    remark = str(material.get("备注说明", ""))
    designs = store.rows("design")
    matched_design = None
    for design in designs:
        if str(design.get("备注说明", "")) == remark:
            matched_design = design
            break
    booth = store.find_booth(remark) if remark else None
    return {
        "ok": True,
        "material": material,
        "design": matched_design,
        "booth": booth,
        "booth_no": remark,
        "linked": matched_design is not None,
    }


def incident_venue_info(incident_id: int) -> dict[str, Any]:
    """查找突发事件对应的场馆信息（事件→场馆）。"""
    incident = store.find("incident", incident_id)
    if incident is None:
        return {"ok": False, "reason": f"事件记录 {incident_id} 不存在"}
    location = str(incident.get("发生位置", ""))
    matched_venue = None
    for venue in store.rows("venue"):
        if str(venue.get("场馆名称", "")) in location or location in str(venue.get("场馆名称", "")):
            matched_venue = venue
            break
    booth_no = location.split("顶部")[0] if "顶部" in location else location
    booth = store.find_booth(booth_no) if booth_no else None
    if booth and not matched_venue:
        venue_name = str(booth.get("所属区域", ""))
        for venue in store.rows("venue"):
            if str(venue.get("场馆名称", "")) == venue_name:
                matched_venue = venue
                break
    return {
        "ok": True,
        "incident": incident,
        "venue": matched_venue,
        "booth": booth,
        "linked": matched_venue is not None or booth is not None,
    }


def handover_schedule_info(handover_id: int) -> dict[str, Any]:
    """查找交场确认对应的排期信息（交场→排期）。"""
    handover = store.find("handover", handover_id)
    if handover is None:
        return {"ok": False, "reason": f"交场单 {handover_id} 不存在"}
    schedules = store.rows("schedule")
    active_schedule = None
    for schedule in schedules:
        if schedule.get("status") == "已确认":
            active_schedule = schedule
            break
    booth_no = str(handover.get("遗留事项", ""))
    booth = store.find_booth(booth_no) if booth_no else None
    return {
        "ok": True,
        "handover": handover,
        "schedule": active_schedule,
        "booth": booth,
        "linked": active_schedule is not None,
    }


def cross_module_snapshot(booth_no: str) -> dict[str, Any]:
    """跨模块全局快照：查询展位的全链路关联数据。"""
    booth = store.find_booth(booth_no)
    if booth is None:
        return {"ok": False, "reason": f"展位 {booth_no} 不存在"}

    venue_name = str(booth.get("所属区域", ""))
    venue = None
    for v in store.rows("venue"):
        if str(v.get("场馆名称", "")) == venue_name:
            venue = v
            break

    exhibitors = [e for e in store.rows("exhibitor")
                  if str(e.get("备注说明", "")) == booth_no]
    designs = [d for d in store.rows("design")
               if str(d.get("备注说明", "")) == booth_no]
    materials = [m for m in store.rows("material")
                 if str(m.get("备注说明", "")) == booth_no]
    electricals = store.booth_electrical(booth_no)
    safeties = store.booth_safety(booth_no)
    lightings = [l for l in store.rows("lighting")
                 if booth_no in str(l.get("备注说明", ""))]
    audio_visuals = [av for av in store.rows("audio_visual")
                     if booth_no in str(av.get("备注说明", ""))]
    furnitures = [f for f in store.rows("furniture")
                  if booth_no in str(f.get("备注说明", ""))]
    constructions = [c for c in store.rows("construction")
                     if booth_no in str(c.get("备注说明", ""))]
    checklists = store.booth_checklist(booth_no)
    change_orders = [co for co in store.rows("change_order")
                     if booth_no in str(co.get("影响展位", ""))]
    handovers = store.booth_handover(booth_no)
    incidents = [inc for inc in store.rows("incident")
                 if booth_no in str(inc.get("发生位置", ""))]

    return {
        "ok": True,
        "booth_no": booth_no,
        "booth": booth,
        "venue": venue,
        "exhibitors": exhibitors,
        "designs": designs,
        "materials": materials,
        "electricals": electricals,
        "safeties": safeties,
        "lightings": lightings,
        "audio_visuals": audio_visuals,
        "furnitures": furnitures,
        "constructions": constructions,
        "checklists": checklists,
        "change_orders": change_orders,
        "handovers": handovers,
        "incidents": incidents,
        "module_count": sum(1 for v in [
            booth, venue, exhibitors, designs, materials, electricals,
            safeties, lightings, audio_visuals, furnitures, constructions,
            checklists, change_orders, handovers, incidents
        ] if v),
    }


# ---------- 配额综合视图 ----------

def quota_summary() -> dict[str, Any]:
    """全场面积配额与功率配额的综合结论。"""
    venues = store.rows("venue")
    booths = store.rows("booth")
    quota_results: list[dict[str, Any]] = []

    for venue in venues:
        if venue.get("status") != "已确认":
            continue
        v_result = check_venue_capacity(int(venue.get("id", 0)))
        quota_results.append({
            "venue": venue.get("场馆名称", ""),
            "venue_id": venue.get("id"),
            **v_result,
        })

    booth_power_results: list[dict[str, Any]] = []
    for booth in booths:
        if booth.get("status") != "已确认":
            continue
        booth_no = str(booth.get("展位编号", ""))
        if booth_no:
            p_result = check_electrical_quota(booth_no)
            if p_result.get("quota"):
                booth_power_results.append(p_result)

    schedule_conflicts = detect_schedule_conflicts()
    dag_cycle = detect_cycle(store.rows("construction"))

    return {
        "area_quotas": quota_results,
        "power_quotas": booth_power_results,
        "schedule_conflicts": schedule_conflicts,
        "schedule_conflict_count": len(schedule_conflicts),
        "dag_cycle": dag_cycle,
        "dag_ok": dag_cycle is None,
        "overall_ok": all(q.get("ok", True) for q in quota_results)
                       and all(p.get("ok", True) for p in booth_power_results)
                       and len(schedule_conflicts) == 0
                       and dag_cycle is None,
    }