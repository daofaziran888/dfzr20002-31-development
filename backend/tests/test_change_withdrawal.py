"""变更影响筛选/撤回、图纸签结冲突与桁架吊装受理的业务链路测试。

覆盖需求：
1. 变更影响筛选：按变更单/展位/关键词只筛出该变更曾触及的明细，撤回入口可定位桁架。
2. 撤回只作用于该变更触及的记录，生成带唯一撤回号的回执，旧撤回号只对应一次办理；
   未被牵连的明细与材料签收照常。
3. 原图签结与修订图签结的基础检查都合格、都能按编号回查；仅修订图附实测合格的
   吊挂点负荷凭据。
4. 同一交场唯一签结位置只能受理一份签结，冲突时拒绝并可显式接替。
5. 吊装请求只被含合格负荷凭据的签结受理，缺证时给出无法办理的原因。
"""
import sys
import unittest

import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import exhibition, service_for
from app.store import store

CHANGE_ID = 2
BOOTH = "BOOT-A01"
HANDOVER_ID = 3
ORIGINAL_SIGNOFF = "DRAW-SIGN-0001"
REVISED_SIGNOFF = "DRAW-SIGN-0002"
HOISTING_NODE = 6


class ChangeWithdrawalTestBase(unittest.TestCase):
    """每个用例前后把 A01 相关状态复位，保证与既有用例隔离。"""

    def setUp(self):
        # 进度节点：1、2 变更回退待重办；6 为待办理的桁架吊装
        for node_id, status in ((1, "待确认"), (2, "待确认"), (6, "待确认")):
            node = store.find("construction", node_id)
            node["status"] = status
            node["pending"] = status != "已确认"
            node["abnormal"] = node_id in (1, 2)
            node.pop("关联签结编号", None)
        for node_id in (1, 2):
            store.find("construction", node_id)["关联变更"] = CHANGE_ID
            store.find("construction", node_id)["撤回状态"] = "变更回退待重办"

        # 验收项：1、2 变更回退待重办；3 未被牵连已签收；4 待签收
        for cid in (1, 2):
            item = store.find("checklist", cid)
            item["status"] = "待确认"
            item["pending"] = True
            item["abnormal"] = True
            item["关联变更"] = CHANGE_ID
            item["撤回状态"] = "变更回退待重办"
        item3 = store.find("checklist", 3)
        item3["status"] = "已确认"
        item3["pending"] = False
        item3["abnormal"] = False
        item4 = store.find("checklist", 4)
        item4["status"] = "待确认"
        item4["pending"] = True
        item4["abnormal"] = False

        change = store.find("change_order", CHANGE_ID)
        change["status"] = "已确认"
        change["pending"] = False
        change["abnormal"] = False

        handover = store.find("handover", HANDOVER_ID)
        handover["status"] = "草稿"
        handover["pending"] = True
        handover["abnormal"] = False
        handover["关联签结编号"] = ""

        # 清空撤回回执台账，保证撤回号计数从干净状态开始
        store.rows("change_withdrawal").clear()

    def tearDown(self):
        # 清理测试中临时登记的物料
        for material in list(store.rows("material")):
            if str(material.get("备注说明", "")).startswith("WITHDRAW-TEST"):
                store.rows("material").remove(material)
        # 清理可能残留的回执
        store.rows("change_withdrawal").clear()
        # 复位交场签结绑定
        handover = store.find("handover", HANDOVER_ID)
        if handover is not None:
            handover["关联签结编号"] = ""
            handover["status"] = "草稿"
            handover["pending"] = True
        # 复位变更单
        change = store.find("change_order", CHANGE_ID)
        if change is not None:
            change["status"] = "已确认"
            change["pending"] = False


class TestChangeImpactFilter(ChangeWithdrawalTestBase):
    """变更影响筛选：撤回入口只暴露该变更曾触及的明细。"""

    def test_impact_only_returns_records_touched_by_change(self):
        result = exhibition.change_impact_details(CHANGE_ID)
        self.assertTrue(result["ok"])
        node_ids = {n["id"] for n in result["nodes"]}
        item_ids = {c["id"] for c in result["checklists"]}
        self.assertEqual(node_ids, {1, 2})
        self.assertEqual(item_ids, {1, 2})
        # 未被该变更触及的吊装节点和验收项3、4 不在清单里
        self.assertNotIn(6, node_ids)
        self.assertTrue(all(i not in item_ids for i in (3, 4)))
        self.assertEqual(result["total"], 4)

    def test_impact_filter_by_module(self):
        only_nodes = exhibition.change_impact_details(CHANGE_ID, module="construction")
        self.assertEqual({n["id"] for n in only_nodes["nodes"]}, {1, 2})
        self.assertEqual(only_nodes["checklists"], [])
        only_items = exhibition.change_impact_details(CHANGE_ID, module="checklist")
        self.assertEqual({c["id"] for c in only_items["checklists"]}, {1, 2})
        self.assertEqual(only_items["nodes"], [])

    def test_impact_filter_by_booth_and_keyword_locates_truss(self):
        by_booth = exhibition.change_impact_details(CHANGE_ID, booth_no=BOOTH)
        self.assertEqual(by_booth["total"], 4)
        other_booth = exhibition.change_impact_details(CHANGE_ID, booth_no="BOOT-A02")
        self.assertEqual(other_booth["total"], 0)
        # 用原变更筛选、关键词定位桁架相关节点
        located = exhibition.change_impact_details(CHANGE_ID, keyword="基础结构")
        self.assertEqual({n["id"] for n in located["nodes"]}, {1})

    def test_nonexistent_change_rejected(self):
        result = exhibition.change_impact_details(999)
        self.assertFalse(result["ok"])

    def test_other_change_has_no_touched_records(self):
        # 变更单1尚未签发，没有任何带其标记的受影响明细
        result = exhibition.change_impact_details(1)
        self.assertTrue(result["ok"])
        self.assertEqual(result["total"], 0)


class TestChangeWithdrawal(ChangeWithdrawalTestBase):
    """撤回办理：只撤该变更触及的记录，回执唯一、可回查，材料签收不受牵连。"""

    def test_withdraw_restores_only_touched_records_and_issues_receipt(self):
        result = exhibition.withdraw_change(CHANGE_ID)
        self.assertTrue(result["ok"], result.get("reason"))
        receipt_no = result["receipt_no"]
        self.assertTrue(receipt_no.startswith("WITH-"))

        # 被触及的节点、验收项恢复为已确认，并摘除变更标记
        for node_id in (1, 2):
            node = store.find("construction", node_id)
            self.assertEqual(node["status"], "已确认")
            self.assertNotIn("关联变更", node)
            self.assertNotIn("撤回状态", node)
        for cid in (1, 2):
            item = store.find("checklist", cid)
            self.assertEqual(item["status"], "已确认")
            self.assertNotIn("关联变更", item)
        self.assertEqual({n["id"] for n in result["restored_nodes"]}, {1, 2})
        self.assertEqual({c["id"] for c in result["restored_checklists"]}, {1, 2})

        # 未被牵连的记录维持原状
        self.assertEqual(store.find("construction", 6)["status"], "待确认")
        self.assertEqual(store.find("checklist", 3)["status"], "已确认")
        self.assertEqual(store.find("checklist", 4)["status"], "待确认")

        # 变更单进入已撤回
        self.assertEqual(store.find("change_order", CHANGE_ID)["status"], "已撤回")

        # 回执落台账，按撤回号、按变更单、按展位都能回查
        self.assertEqual(len(store.rows("change_withdrawal")), 1)
        by_no = exhibition.get_withdrawal_receipt(receipt_no)
        self.assertTrue(by_no["ok"])
        self.assertEqual(by_no["receipt"]["撤回号"], receipt_no)
        self.assertEqual(len(exhibition.withdrawal_receipts_for_change(CHANGE_ID)), 1)
        booth_receipts = exhibition.withdrawal_receipts_for_booth(BOOTH)
        self.assertEqual(len(booth_receipts), 1)

    def test_withdraw_respects_filters(self):
        # 只撤回进度模块，验收项仍保留回退标记
        result = exhibition.withdraw_change(CHANGE_ID, module="construction")
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["restored_nodes"]), 2)
        self.assertEqual(result["restored_checklists"], [])
        item1 = store.find("checklist", 1)
        self.assertEqual(item1["status"], "待确认")
        self.assertEqual(item1.get("关联变更"), CHANGE_ID)
        # 仍存在待撤回的验收项，回执记录的恢复范围仅限节点
        receipt = result["receipt"]
        self.assertEqual(receipt["恢复节点数"], 2)
        self.assertEqual(receipt["恢复验收项数"], 0)

    def test_old_withdrawal_no_serves_single_handling(self):
        first = exhibition.withdraw_change(CHANGE_ID)
        self.assertTrue(first["ok"])
        first_no = first["receipt_no"]
        # 重复提交不二次办理，直接退回原撤回号回执
        second = exhibition.withdraw_change(CHANGE_ID)
        self.assertTrue(second["ok"])
        self.assertTrue(second["idempotent"])
        self.assertEqual(second["receipt_no"], first_no)
        self.assertEqual(len(store.rows("change_withdrawal")), 1)
        # 通用动作入口同样拦截重复撤回
        svc = service_for("change_order")
        entry, message = svc.run_action(CHANGE_ID, "撤回变更")
        self.assertIsNone(entry)
        self.assertIn("只对应一次办理", message)
        # 不存在的撤回号回查失败
        self.assertFalse(exhibition.get_withdrawal_receipt("WITH-9999")["ok"])

    def test_withdraw_skips_already_rehandled_records(self):
        # 节点1已被人工重新办理（不再处于回退待重办状态），撤回只恢复节点2
        node1 = store.find("construction", 1)
        node1["status"] = "已确认"
        node1["pending"] = False
        result = exhibition.withdraw_change(CHANGE_ID)
        self.assertTrue(result["ok"])
        self.assertEqual({n["id"] for n in result["restored_nodes"]}, {2})
        skipped = {(h["module"], h["id"]) for h in result["already_handled"]}
        self.assertIn(("construction", 1), skipped)

    def test_material_signoff_unaffected_after_withdrawal(self):
        # 撤回后未被牵连的材料签收照常可办
        exhibition.withdraw_change(CHANGE_ID)
        material_svc = service_for("material")
        entry, errors = material_svc.create_entry({
            "物料名称": "撤回测试专用型材", "规格型号": "TEST-40", "配额数量": 10,
            "所属施工": "结构搭建", "备注说明": "WITHDRAW-TEST BOOT-A01",
        })
        self.assertEqual(errors, [])
        self.assertIsNotNone(entry)
        signed, message = material_svc.run_action(entry["id"], "领用物料")
        self.assertIsNotNone(signed, message)
        self.assertEqual(signed["status"], "已确认")

    def test_withdraw_records_events_for_receipt_and_restoration(self):
        exhibition.withdraw_change(CHANGE_ID)
        withdrawal_events = store.event_log.for_module("change_withdrawal")
        self.assertTrue(any(e["action"] == "生成撤回回执" for e in withdrawal_events))
        construction_events = store.event_log.for_module("construction")
        self.assertTrue(any(e["action"] == "撤回变更-恢复办理" for e in construction_events))


class TestDrawingSignoffConflict(ChangeWithdrawalTestBase):
    """两份签结在同一交场唯一签结位置上的冲突。"""

    def _sign_off_all_checklists(self):
        for cid in (1, 2, 3, 4):
            item = store.find("checklist", cid)
            item["status"] = "已确认"
            item["pending"] = False
            item.pop("关联变更", None)
            item.pop("撤回状态", None)

    def test_basic_checks_valid_and_lookup_by_no(self):
        for signoff_no in (ORIGINAL_SIGNOFF, REVISED_SIGNOFF):
            signoff = exhibition.find_drawing_signoff(signoff_no)
            self.assertIsNotNone(signoff)
            self.assertEqual(signoff["基础检查"], "合格")
        original = exhibition.find_drawing_signoff(ORIGINAL_SIGNOFF)
        revised = exhibition.find_drawing_signoff(REVISED_SIGNOFF)
        self.assertFalse(exhibition.signoff_has_qualified_load(original),
                         "原图签结无吊挂点负荷凭据，不满足吊装受理")
        self.assertTrue(exhibition.signoff_has_qualified_load(revised),
                        "修订图签结附实测合格的吊挂点负荷凭据")
        self.assertIsNone(exhibition.find_drawing_signoff("DRAW-SIGN-9999"))

    def test_handover_gate_blocks_before_checklist_signed(self):
        result = exhibition.confirm_handover_with_signoff(HANDOVER_ID, REVISED_SIGNOFF)
        self.assertFalse(result["ok"])
        self.assertIn("未签收", result["reason"])

    def test_unique_slot_conflict_and_supersede(self):
        self._sign_off_all_checklists()
        # 先用原图签结核销交场
        first = exhibition.confirm_handover_with_signoff(HANDOVER_ID, ORIGINAL_SIGNOFF)
        self.assertTrue(first["ok"], first.get("reason"))
        self.assertEqual(store.find("handover", HANDOVER_ID)["关联签结编号"], ORIGINAL_SIGNOFF)

        # 修订图签结在同一唯一签结位置冲突，默认拒绝
        conflict = exhibition.confirm_handover_with_signoff(HANDOVER_ID, REVISED_SIGNOFF)
        self.assertFalse(conflict["ok"])
        self.assertTrue(conflict["conflict"])
        self.assertEqual(conflict["existing_signoff_no"], ORIGINAL_SIGNOFF)
        self.assertEqual(conflict["incoming_signoff_no"], REVISED_SIGNOFF)
        # 冲突未解决前绑定关系不变
        self.assertEqual(store.find("handover", HANDOVER_ID)["关联签结编号"], ORIGINAL_SIGNOFF)

        # 显式接替后修订图签结进入该位置，原图签结仍可按编号回查
        resolved = exhibition.confirm_handover_with_signoff(
            HANDOVER_ID, REVISED_SIGNOFF, supersede=True)
        self.assertTrue(resolved["ok"])
        self.assertTrue(resolved["conflict_resolved"])
        self.assertEqual(store.find("handover", HANDOVER_ID)["关联签结编号"], REVISED_SIGNOFF)
        self.assertIsNotNone(exhibition.find_drawing_signoff(ORIGINAL_SIGNOFF))
        self.assertIsNotNone(exhibition.find_drawing_signoff(REVISED_SIGNOFF))

    def test_handover_signoff_status_reflects_binding(self):
        self._sign_off_all_checklists()
        status_before = exhibition.handover_signoff_status(HANDOVER_ID)
        self.assertTrue(status_before["ok"])
        self.assertEqual(status_before["bound_signoff_no"], "")
        exhibition.confirm_handover_with_signoff(HANDOVER_ID, REVISED_SIGNOFF)
        status_after = exhibition.handover_signoff_status(HANDOVER_ID)
        self.assertEqual(status_after["bound_signoff_no"], REVISED_SIGNOFF)
        self.assertTrue(status_after["load_qualified"])


class TestHoistingCredentialGate(ChangeWithdrawalTestBase):
    """桁架吊装受理：只认含合格吊挂点负荷凭据的签结。"""

    def _sign_off_all_checklists(self):
        for cid in (1, 2, 3, 4):
            item = store.find("checklist", cid)
            item["status"] = "已确认"
            item["pending"] = False
            item.pop("关联变更", None)
            item.pop("撤回状态", None)

    def _confirm_with(self, signoff_no, supersede=False):
        self._sign_off_all_checklists()
        return exhibition.confirm_handover_with_signoff(
            HANDOVER_ID, signoff_no, supersede=supersede)

    def test_hoisting_blocked_when_no_handover(self):
        result = exhibition.evaluate_hoisting(HOISTING_NODE)
        self.assertFalse(result["ok"])
        self.assertIn("交场", result["reason"])

    def test_hoisting_blocked_when_signoff_missing_load_certificate(self):
        self._confirm_with(ORIGINAL_SIGNOFF)
        result = exhibition.evaluate_hoisting(HOISTING_NODE)
        self.assertFalse(result["ok"])
        self.assertIn("吊挂点负荷凭据", result["reason"])
        # 候选里能看到原图签结缺证
        self.assertEqual(len(result["candidates"]), 1)
        self.assertFalse(result["candidates"][0]["qualified"])
        # 缺证时办理动作同样被拒，节点不被推进
        action = exhibition.do_hoisting(HOISTING_NODE)
        self.assertFalse(action["ok"])
        self.assertEqual(store.find("construction", HOISTING_NODE)["status"], "待确认")

    def test_revised_signoff_accepts_hoisting_and_advances_node(self):
        self._confirm_with(ORIGINAL_SIGNOFF)
        exhibition.confirm_handover_with_signoff(HANDOVER_ID, REVISED_SIGNOFF, supersede=True)
        evaluation = exhibition.evaluate_hoisting(HOISTING_NODE)
        self.assertTrue(evaluation["ok"], evaluation.get("reason"))
        self.assertEqual(evaluation["accepted_signoff_no"], REVISED_SIGNOFF)

        done = exhibition.do_hoisting(HOISTING_NODE)
        self.assertTrue(done["ok"])
        node = store.find("construction", HOISTING_NODE)
        self.assertEqual(node["status"], "已确认")
        self.assertEqual(node["关联签结编号"], REVISED_SIGNOFF)

    def test_non_hoisting_node_rejected(self):
        result = exhibition.evaluate_hoisting(1)
        self.assertFalse(result["ok"])
        self.assertIn("吊装", result["reason"])

    def test_nonexistent_node_rejected(self):
        self.assertFalse(exhibition.evaluate_hoisting(9999)["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
