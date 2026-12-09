import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


import random

from wechat_muse_bridge import aes
from wechat_muse_bridge.plugins import intel, site_service, vault
from wechat_muse_bridge.plugins.privacy import (
    EncryptedStore, PrivacyMode, RecallTracker, VaultCryptoError,
    decrypt_blob, encrypt_blob, mask_amounts, mask_bank_card, mask_id_number,
    mask_phone, mask_sensitive)
from wechat_muse_bridge.provider import Provider


class TestAesDecrypt(unittest.TestCase):
    def test_roundtrip_random(self):
        rng = random.Random(3)
        for _ in range(20):
            key = bytes(rng.randrange(256) for _ in range(16))
            data = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 200)))
            self.assertEqual(aes.decrypt_ecb(key, aes.encrypt_ecb(key, data)), data)

    def test_bad_padding_rejected(self):
        key = bytes(16)
        ct = bytearray(aes.encrypt_ecb(key, b"hello"))
        ct[-1] ^= 1
        with self.assertRaises(ValueError):
            aes.decrypt_ecb(key, bytes(ct))


class TestMasking(unittest.TestCase):
    def test_phone(self):
        self.assertEqual(mask_phone("打13989826899找我"), "打139****6899找我")

    def test_id_number(self):
        out = mask_id_number("证件 330106199001011234")
        self.assertNotIn("19900101", out)
        self.assertTrue(out.endswith("1234"))

    def test_bank_card(self):
        out = mask_bank_card("卡号6222021234567890123")
        self.assertNotIn("1234567890", out)

    def test_amount_with_currency(self):
        self.assertEqual(mask_amounts("余额 ¥12,345.67"), "余额 ¥***")

    def test_amount_without_currency_kept(self):
        self.assertEqual(mask_amounts("共 500 条"), "共 500 条")

    def test_mask_sensitive_combo(self):
        out = mask_sensitive("手机13989826899 余额¥100")
        self.assertNotIn("13989826899", out)
        self.assertNotIn("¥100", out)

    def test_randomized_no_raw_phone_leak(self):
        rng = random.Random(1)
        for _ in range(50):
            phone = "1" + str(rng.choice([3, 5, 7, 8, 9])) + "".join(
                str(rng.randrange(10)) for _ in range(9))
            out = mask_phone(f"联系{phone}谢谢")
            self.assertNotIn(phone, out)


class TestPrivacyMode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_masking_on(self):
        pm = PrivacyMode(self.tmp.name)
        self.assertTrue(pm.masking)
        self.assertFalse(pm.anti_peek)

    def test_render_masks(self):
        pm = PrivacyMode(self.tmp.name)
        self.assertIn("¥***", pm.render("余额¥500"))

    def test_full_amounts(self):
        pm = PrivacyMode(self.tmp.name)
        pm.set_full_amounts(True)
        self.assertIn("¥500", pm.render("余额¥500"))
        self.assertNotIn("13989826899", pm.render("13989826899"))

    def test_masking_off(self):
        pm = PrivacyMode(self.tmp.name)
        pm.set_masking(False)
        self.assertEqual(pm.render("余额¥500"), "余额¥500")

    def test_anti_peek_hides_raw(self):
        pm = PrivacyMode(self.tmp.name)
        pm.set_anti_peek(True)
        line = pm.briefing_line("张三", "我的银行卡密码是123456")
        self.assertNotIn("123456", line)
        self.assertIn("防窥屏", line)

    def test_persistence(self):
        pm = PrivacyMode(self.tmp.name)
        pm.set_anti_peek(True)
        self.assertTrue(PrivacyMode(self.tmp.name).anti_peek)


class TestRecall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rt = RecallTracker(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pending_alerts_once(self):
        self.rt.record_recall("张三", "m1", "在吗")
        self.assertEqual(len(self.rt.pending_alerts()), 1)
        self.assertEqual(self.rt.pending_alerts(), [])

    def test_alert_text_masked(self):
        ev = self.rt.record_recall("张三", "m1", "手机13989826899")
        pm = PrivacyMode(self.tmp.name)
        self.assertNotIn("13989826899", self.rt.alert_text(ev, pm))


class TestEncryptedStore(unittest.TestCase):
    def test_blob_roundtrip(self):
        blob = encrypt_blob("pw123", "秘密数据".encode())
        self.assertEqual(decrypt_blob("pw123", blob), "秘密数据".encode())

    def test_wrong_passphrase(self):
        blob = encrypt_blob("right", b"data")
        with self.assertRaises(VaultCryptoError):
            decrypt_blob("wrong", blob)

    def test_tamper_detected(self):
        blob = bytearray(encrypt_blob("pw", b"data"))
        blob[20] ^= 1
        with self.assertRaises(VaultCryptoError):
            decrypt_blob("pw", bytes(blob))

    def test_store_roundtrip_and_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            store = EncryptedStore(d, "pw")
            store.save({"a": 1})
            self.assertEqual(EncryptedStore(d, "pw").load(), {"a": 1})
            mode = oct(os.stat(store.path).st_mode)[-3:]
            self.assertEqual(mode, "600")

    def test_store_wrong_passphrase(self):
        with tempfile.TemporaryDirectory() as d:
            EncryptedStore(d, "pw1").save({"a": 1})
            with self.assertRaises(VaultCryptoError):
                EncryptedStore(d, "pw2").load()

    def test_store_wipe(self):
        with tempfile.TemporaryDirectory() as d:
            store = EncryptedStore(d, "pw")
            store.save({"a": 1})
            store.wipe()
            self.assertEqual(store.load(), {})

    def test_empty_passphrase_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(VaultCryptoError):
                EncryptedStore(d, "")


class TestVault(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.v = vault.DataVault(self.tmp.name, "pw-test")

    def tearDown(self):
        self.tmp.cleanup()

    def test_contacts_csv_cn_headers(self):
        n = self.v.import_contacts_csv("姓名,电话\n张三,13900000000\n李四,13800000000")
        self.assertEqual(n, 2)

    def test_vcard(self):
        text = "BEGIN:VCARD\nFN:王五\nTEL;CELL:13700000000\nEND:VCARD"
        self.assertEqual(self.v.import_vcard(text), 1)
        self.assertEqual(self.v.data["contacts"][0]["name"], "王五")

    def test_sms_import(self):
        text = "2026-12-01 10:00 银行 您的验证码是123456\n无效行"
        self.assertEqual(self.v.import_sms(text), 1)

    def test_bill_parse_and_board(self):
        bill = ("交易时间,交易对方,金额,收/支,余额\n"
                "2026-12-01,公司,5000,收入,8000\n"
                "2026-12-02,超市,200,支出,7800")
        self.assertEqual(self.v.import_bill(bill, "支付宝"), 2)
        board = self.v.board()
        self.assertIn("支付宝", board)
        self.assertIn("4800", board)

    def test_board_masked_by_default(self):
        self.v.add_balance_manual("微信", 12345)
        pm = PrivacyMode(self.tmp.name)
        self.assertIn("¥***", self.v.board(pm))

    def test_bill_bad_amount_skipped(self):
        bill = "金额,收/支\nabc,收入\n100,收入"
        self.assertEqual(self.v.import_bill(bill, "x"), 1)

    def test_manual_balance(self):
        self.v.add_balance_manual("银行卡", 9000)
        self.assertIn("9000", self.v.board())

    def test_export_and_delete(self):
        self.v.import_contacts_csv("name,phone\nA,1")
        exported = self.v.export_json()
        self.assertIn("A", exported)
        self.v.delete_all()
        self.assertEqual(self.v.summary()["contacts"], 0)

    def test_audit_trail_complete(self):
        self.v.import_contacts_csv("name,phone\nA,1")
        self.v.board()
        self.v.delete_all()
        actions = [a["action"] for a in self.v.audit_trail()]
        self.assertIn("import_contacts_csv", actions)
        self.assertIn("view_board", actions)
        self.assertIn("delete_all", actions)

    def test_persistence_encrypted(self):
        self.v.import_contacts_csv("name,phone\n张三,139")
        raw = (self.v.store.path).read_bytes()
        self.assertNotIn("张三".encode(), raw)
        v2 = vault.DataVault(self.tmp.name, "pw-test")
        self.assertEqual(v2.summary()["contacts"], 1)

    def test_balance_board_reference(self):
        bills = vault.parse_bill_csv(
            "amount,direction\n100,in\n30,out\n50,in", account="a")
        board = vault.balance_board(bills)
        self.assertIn("120", board)


class TestIntel(unittest.TestCase):
    def test_briefing_flags_paid_gate(self):
        out = intel.screening_briefing(intel.STARTER_CATALOGUE)
        self.assertIn("付费门槛", out)
        self.assertIn("不承诺收益", out)

    def test_briefing_industry_filter(self):
        out = intel.screening_briefing(intel.STARTER_CATALOGUE, industry="内容")
        self.assertIn("CSDN", out)

    def test_briefing_empty(self):
        self.assertIn("暂无", intel.screening_briefing([], industry="x"))

    def test_subscription_match_and_dedupe(self):
        with tempfile.TemporaryDirectory() as d:
            eng = intel.SubscriptionEngine(d)
            eng.subscribe("数据清洗")
            items = [{"id": "1", "title": "需要数据清洗外包", "platform": "公开帖"}]
            self.assertEqual(len(eng.match(items)), 1)
            self.assertEqual(eng.match(items), [])

    def test_subscription_industry_gate(self):
        with tempfile.TemporaryDirectory() as d:
            eng = intel.SubscriptionEngine(d)
            eng.subscribe("清洗", industry="餐饮")
            items = [{"id": "1", "title": "数据清洗", "industry": "金融"}]
            self.assertEqual(eng.match(items), [])

    def test_unsubscribe(self):
        with tempfile.TemporaryDirectory() as d:
            eng = intel.SubscriptionEngine(d)
            eng.subscribe("x")
            self.assertTrue(eng.unsubscribe("x"))
            self.assertFalse(eng.unsubscribe("x"))

    def test_match_randomized_reference(self):
        rng = random.Random(8)
        with tempfile.TemporaryDirectory() as d:
            eng = intel.SubscriptionEngine(d)
            kws = ["数据", "设计", "翻译", "开发"]
            for k in kws:
                eng.subscribe(k)
            items = []
            expected = []
            for i in range(100):
                title = rng.choice(kws + ["其他"]) + f" 需求{i}"
                items.append({"id": str(i), "title": title})
                if any(k in title for k in kws):
                    expected.append(str(i))
            matched = eng.match(items)
            self.assertEqual([m["id"] for m in matched], expected)

    def test_alert_text(self):
        with tempfile.TemporaryDirectory() as d:
            eng = intel.SubscriptionEngine(d)
            text = eng.alert_text([{"title": "招设计", "matched_keyword": "设计",
                                    "platform": "公开帖"}])
            self.assertIn("商机提醒", text)
            self.assertIn("核实", text)


class TestSiteService(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.desk = site_service.WorkOrderDesk(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_and_summary(self):
        o = self.desk.create("site", "餐饮", "获客")
        self.assertTrue(o.id.startswith("WO-"))
        self.assertIn("餐饮", o.summary())

    def test_state_machine_happy_path(self):
        o = self.desk.create("promotion", "电商", "引流")
        for target in ("scoping", "quoted", "in_progress", "delivered", "closed"):
            self.desk.advance(o.id, target)
        self.assertEqual(self.desk.get(o.id).state, "closed")

    def test_invalid_transition(self):
        o = self.desk.create("site", "餐饮", "获客")
        with self.assertRaises(site_service.WorkOrderError):
            self.desk.advance(o.id, "delivered")

    def test_closed_is_terminal(self):
        o = self.desk.create("site", "餐饮", "获客")
        self.desk.advance(o.id, "closed")
        with self.assertRaises(site_service.WorkOrderError):
            self.desk.advance(o.id, "scoping")

    def test_unknown_order(self):
        with self.assertRaises(site_service.WorkOrderError):
            self.desk.advance("WO-nope", "scoping")

    def test_validation(self):
        with self.assertRaises(site_service.WorkOrderError):
            self.desk.create("bad", "餐饮", "获客")
        with self.assertRaises(site_service.WorkOrderError):
            self.desk.create("site", "", "获客")
        with self.assertRaises(site_service.WorkOrderError):
            self.desk.create("site", "餐饮", "获客", "platinum")

    def test_persistence(self):
        o = self.desk.create("site", "餐饮", "获客")
        desk2 = site_service.WorkOrderDesk(self.tmp.name)
        self.assertEqual(desk2.get(o.id).industry, "餐饮")

    def test_intake_reply_mentions_entitlement(self):
        o = self.desk.create("site", "餐饮", "获客")
        self.assertIn("企业版含一次建站", self.desk.intake_reply(o))

    def test_site_briefing(self):
        out = site_service.site_data_briefing({"indexed_pages": 53, "leads_week": 2})
        self.assertIn("53", out)
        self.assertIn("待采集", out)

    def test_weekly_report(self):
        self.desk.create("site", "餐饮", "获客")
        out = site_service.weekly_report(self.desk, {"indexed_pages": 10})
        self.assertIn("周报", out)
        self.assertIn("WO-", out)

    def test_ad_creative_degrades(self):
        self.assertIn("生成模型", site_service.ad_creative(Provider(), "奶茶"))


class TestEnterpriseGating(unittest.TestCase):
    def test_enterprise_features_matrix(self):
        from wechat_muse_bridge.license import LicenseManager
        with tempfile.TemporaryDirectory() as d:
            lm = LicenseManager(d)
            lm.record_first_binding()
            self.assertTrue(lm.pro_enabled("privacy_mask"))
            self.assertFalse(lm.pro_enabled("vault"))  # trial = personal tier
            self.assertFalse(lm.pro_enabled("site_service"))

    def test_router_enterprise_locked_in_trial(self):
        from wechat_muse_bridge.license import LicenseManager
        from wechat_muse_bridge.merge import MergedTurn
        from wechat_muse_bridge.plugins.registry import build_router
        from wechat_muse_bridge.queue import QueuedMessage
        from wechat_muse_bridge.router import Context
        with tempfile.TemporaryDirectory() as d:
            lm = LicenseManager(d)
            lm.record_first_binding()
            router = build_router(d, licenses=lm)
            turn = MergedTurn(sender="u", messages=[
                QueuedMessage(msg_id="1", sender="u", text="保险箱 概览")])
            out = router.dispatch(Context(sender="u", turn=turn, data_dir=d,
                                          licenses=lm)).text
            self.assertIn("Pro 功能", out)

    def test_router_privacy_works_in_trial(self):
        from wechat_muse_bridge.license import LicenseManager
        from wechat_muse_bridge.merge import MergedTurn
        from wechat_muse_bridge.plugins.registry import build_router
        from wechat_muse_bridge.queue import QueuedMessage
        from wechat_muse_bridge.router import Context
        with tempfile.TemporaryDirectory() as d:
            lm = LicenseManager(d)
            lm.record_first_binding()
            router = build_router(d, licenses=lm)
            turn = MergedTurn(sender="u", messages=[
                QueuedMessage(msg_id="1", sender="u", text="隐私 预览 余额¥500")])
            out = router.dispatch(Context(sender="u", turn=turn, data_dir=d,
                                          licenses=lm)).text
            self.assertIn("¥***", out)


if __name__ == "__main__":
    unittest.main()
