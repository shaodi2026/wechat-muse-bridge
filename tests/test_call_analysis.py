import os
import random
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.license import LicenseManager
from wechat_muse_bridge.merge import MergedTurn
from wechat_muse_bridge.plugins import call_analysis as ca
from wechat_muse_bridge.plugins.registry import build_router
from wechat_muse_bridge.queue import QueuedMessage
from wechat_muse_bridge.router import Context


def naive_keyword_hits(keywords, text):
    return [kw for kw in keywords if kw and kw in text]


class TestExtraction(unittest.TestCase):
    def test_money_arabic(self):
        out = ca.extract_money("报价是 12,500 元，另加 3万 预付款")
        self.assertTrue(any("12,500" in x for x in out))
        self.assertTrue(any("30,000" in x for x in out))

    def test_money_chinese_numerals(self):
        out = ca.extract_money("总价三万五千元，先付二十万定金")
        joined = " ".join(out)
        self.assertIn("35,000", joined)
        self.assertIn("200,000", joined)

    def test_money_usd(self):
        out = ca.extract_money("budget is 500 USD")
        self.assertTrue(any("$500" in x for x in out))

    def test_money_randomized_reference(self):
        rng = random.Random(20261210)
        for _ in range(60):
            amount = rng.randint(1, 999999)
            unit = rng.choice(["元", "万", "块"])
            text = f"这笔费用 {amount}{unit} 需要确认"
            out = ca.extract_money(text)
            expected = amount * 10000 if unit == "万" else amount
            self.assertTrue(any(f"{expected:,}" in x for x in out),
                            (text, out))

    def test_dates(self):
        out = ca.extract_dates("下周三 15:30 开会，12月20日交付")
        self.assertIn("下周三", out)
        self.assertIn("15:30", out)
        self.assertIn("12月20日", out)

    def test_keyword_highlights_randomized(self):
        rng = random.Random(7)
        pool = ["合同", "天气", "付款", "电影", "交付", "足球", "风险"]
        for _ in range(50):
            keywords = rng.sample(pool, 3)
            words = rng.sample(pool, rng.randint(1, 4))
            text = "聊聊" + "和".join(words)
            analyzer = ca.IncrementalAnalyzer(keywords)
            fresh = analyzer.feed(ca.Segment(0, 0, 1, text, "对方"))
            got = [h.text for h in fresh if h.kind == "keyword"]
            self.assertEqual(got, naive_keyword_hits(keywords, text))

    def test_commitment_and_action(self):
        analyzer = ca.IncrementalAnalyzer()
        fresh = analyzer.feed(ca.Segment(
            0, 0, 3, "我保证周五前把合同发给你，张三负责跟进付款", "我"))
        kinds = [h.kind for h in fresh]
        self.assertIn("commitment", kinds)
        self.assertTrue(analyzer.actions)

    def test_emotion_trend_rising(self):
        analyzer = ca.IncrementalAnalyzer()
        for i, text in enumerate(["问题很多，担心延期，压力大",
                                  "还是有点担心，风险不小",
                                  "好多了，顺利推进",
                                  "太好了，很满意，感谢配合"]):
            analyzer.feed(ca.Segment(i, i * 3, i * 3 + 3, text, "对方"))
        self.assertIn("升温", analyzer.emotion_trend())

    def test_emotion_trend_falling(self):
        analyzer = ca.IncrementalAnalyzer()
        for i, text in enumerate(["很好，很满意，顺利",
                                  "不错，感谢",
                                  "开始担心延期和风险",
                                  "不行，投诉很多，失望"]):
            analyzer.feed(ca.Segment(i, i * 3, i * 3 + 3, text, "对方"))
        self.assertIn("走低", analyzer.emotion_trend())

    def test_notes_fields_complete(self):
        analyzer = ca.IncrementalAnalyzer()
        analyzer.feed(ca.Segment(0, 0, 4, "报价 50000 元，下周三交付", "对方"))
        analyzer.feed(ca.Segment(1, 4, 8, "就这么定，我同意这个方案", "我"))
        notes = analyzer.build_notes(mode="live", consent_confirmed=True)
        self.assertTrue(notes.conclusions)
        self.assertTrue(notes.key_numbers)
        self.assertTrue(notes.emotion_trend)
        self.assertIn("报价", notes.transcript)
        rendered = notes.render()
        for field_name in ("结论", "行动项", "关键数字", "情绪走向"):
            self.assertIn(field_name, rendered)


class TestCaptureSession(unittest.TestCase):
    def _session(self):
        return ca.CaptureSession(transcriber=ca.MockTranscriber())

    def test_no_capture_before_consent(self):
        s = self._session()
        with self.assertRaises(ca.CallError):
            s.feed(ca.synthesize_chunk(0, 1, "我", "喂"))
        self.assertEqual(s.frames_accepted, 0)
        s.request_start()
        self.assertEqual(s.state, "awaiting_consent")
        with self.assertRaises(ca.CallError):
            s.feed(ca.synthesize_chunk(0, 1, "我", "喂"))
        self.assertEqual(s.frames_accepted, 0)
        self.assertEqual(s.frames_rejected, 2)
        self.assertEqual(len(s.analyzer.segments), 0)

    def test_consent_script_mentions_consent_and_law(self):
        s = self._session()
        script = s.request_start()
        self.assertIn("同意", script)
        self.assertIn("法规", script)
        self.assertIn("未确认前", script)

    def test_full_live_flow(self):
        s = self._session()
        s.request_start()
        self.assertTrue(s.confirm_consent())
        s.feed(ca.synthesize_chunk(0, 3, "对方", "合同报价 80000 元"))
        s.feed(ca.synthesize_chunk(0, 3, "我", "我保证周五付款"))
        notes = s.stop()
        self.assertEqual(s.state, "stopped")
        self.assertTrue(notes.consent_confirmed)
        self.assertEqual(notes.mode, "live")
        self.assertTrue(any("80,000" in n for n in notes.key_numbers))

    def test_zero_capture_after_stop(self):
        s = self._session()
        s.request_start()
        s.confirm_consent()
        s.feed(ca.synthesize_chunk(0, 2, "我", "开始"))
        accepted = s.frames_accepted
        s.stop()
        with self.assertRaises(ca.CallError):
            s.feed(ca.synthesize_chunk(0, 2, "我", "停后帧"))
        self.assertEqual(s.frames_accepted, accepted)

    def test_pause_rejects_frames(self):
        s = self._session()
        s.request_start()
        s.confirm_consent()
        self.assertTrue(s.pause())
        with self.assertRaises(ca.CallError):
            s.feed(ca.synthesize_chunk(0, 1, "我", "暂停帧"))
        self.assertEqual(s.frames_accepted, 0)
        self.assertTrue(s.resume())
        s.feed(ca.synthesize_chunk(0, 1, "我", "恢复帧"))
        self.assertEqual(s.frames_accepted, 1)

    def test_cancel_before_consent(self):
        s = self._session()
        s.request_start()
        s.cancel()
        self.assertEqual(s.state, "idle")
        self.assertFalse(s.confirm_consent())

    def test_streaming_latency(self):
        s = self._session()
        s.request_start()
        s.confirm_consent()
        chunks = [ca.synthesize_chunk(0, 2, "对方",
                                      f"第{i}段聊合同和付款安排")
                  for i in range(120)]
        start = time.perf_counter()
        for chunk in chunks:
            s.feed(chunk)
        elapsed = time.perf_counter() - start
        per_chunk_ms = elapsed / len(chunks) * 1000
        self.assertLess(per_chunk_ms, 50.0)  # generous bound; bench reports real
        self.assertEqual(len(s.analyzer.segments), 120)

    def test_rolling_summary(self):
        s = self._session()
        s.request_start()
        s.confirm_consent()
        s.feed(ca.synthesize_chunk(0, 3, "对方", "交付时间定在下周三"))
        summary = s.analyzer.rolling_summary()
        self.assertIn("交付", summary)
        self.assertIn("提醒", summary)


class TestRecordingAnalysis(unittest.TestCase):
    def test_recording_notes(self):
        audio = ca.synthesize_audio([
            (0, 4, "对方", "报价 120000 元，含税"),
            (4, 8, "我", "我同意，李四负责对接交付"),
            (8, 12, "对方", "就这么定，12月25日上线"),
        ])
        notes = ca.analyze_recording(audio)
        self.assertEqual(notes.mode, "recording")
        self.assertTrue(any("120,000" in n for n in notes.key_numbers))
        self.assertTrue(notes.actions)

    def test_long_recording_segmented(self):
        lines = [(i * 60, i * 60 + 50, "对方", f"第{i}分钟聊排期和预算")
                 for i in range(12)]
        audio = ca.synthesize_audio(lines)
        parts = ca.segment_audio(audio, max_segment_seconds=300)
        self.assertEqual(len(parts), 3)
        notes = ca.analyze_recording(audio, max_segment_seconds=300)
        self.assertGreaterEqual(notes.duration, 660)

    def test_wav_segmentation(self):
        audio = ca.synthesize_wav(25)
        parts = ca.segment_audio(audio, max_segment_seconds=10)
        self.assertEqual(len(parts), 3)
        self.assertAlmostEqual(ca.wav_duration(parts[0][1]), 10.0, places=1)

    def test_merge_segments_dedupes_seam(self):
        segs = [ca.Segment(0, 0, 5, "我们先聊合同条款"),
                ca.Segment(1, 5, 9, "合同条款然后谈付款")]
        merged = ca.merge_segments(segs)
        self.assertEqual(len(merged), 2)
        self.assertNotIn("合同条款", merged[1].text)

    def test_real_audio_without_provider_degrades(self):
        with self.assertRaises(ca.CallError) as cm:
            ca.analyze_recording(ca.synthesize_wav(2))
        self.assertIn("语音模型", str(cm.exception))

    def test_empty_audio_rejected(self):
        with self.assertRaises(ca.CallError):
            ca.analyze_recording(b"")


class TestCallStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ca.CallStore(self.tmp.name, passphrase="test-pass")

    def tearDown(self):
        self.tmp.cleanup()

    def _notes(self, text="报价 100 元"):
        analyzer = ca.IncrementalAnalyzer()
        analyzer.feed(ca.Segment(0, 0, 3, text, "对方"))
        return analyzer.build_notes(mode="recording")

    def test_save_list_get(self):
        notes = self._notes()
        self.store.save(notes)
        items = self.store.list_notes()
        self.assertEqual(len(items), 1)
        got = self.store.get(notes.note_id)
        self.assertEqual(got.transcript, notes.transcript)

    def test_delete_removes_record(self):
        notes = self._notes()
        self.store.save(notes)
        self.assertTrue(self.store.delete(notes.note_id))
        self.assertIsNone(self.store.get(notes.note_id))
        # The encrypted file no longer carries the note id in plaintext.
        raw = (self.store.store.path).read_bytes()
        self.assertNotIn(notes.note_id.encode(), raw)
        self.assertFalse(self.store.delete(notes.note_id))

    def test_wipe_removes_file(self):
        self.store.save(self._notes())
        self.assertTrue(self.store.store.path.exists())
        self.store.wipe()
        self.assertFalse(self.store.store.path.exists())

    def test_export_json(self):
        notes = self._notes()
        self.store.save(notes)
        exported = self.store.export(notes.note_id)
        self.assertIn(notes.note_id, exported)
        self.assertIn("transcript", exported)

    def test_encrypted_at_rest(self):
        notes = self._notes("秘密报价 99999 元")
        self.store.save(notes)
        raw = self.store.store.path.read_bytes()
        self.assertNotIn("秘密报价".encode(), raw)
        self.assertEqual((self.store.store.path.stat().st_mode & 0o777), 0o600)


class TestCallPlugins(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.licenses = LicenseManager(self.tmp.name)
        self.licenses.record_first_binding()
        self.router = build_router(self.tmp.name, licenses=self.licenses)

    def tearDown(self):
        self.tmp.cleanup()

    def dispatch(self, text, owner=True, extra=None):
        ctx = Context(sender="owner",
                      turn=MergedTurn(sender="owner", messages=[
                          QueuedMessage(msg_id="1", sender="owner",
                                        text=text)]),
                      data_dir=self.tmp.name, licenses=self.licenses,
                      is_owner=owner, extra=extra or {})
        return self.router.dispatch(ctx)

    def test_live_requires_enterprise(self):
        out = self.dispatch("通话陪跑 开始").text
        self.assertIn("Pro 功能", out)
        self.assertIn("企业版", out)

    def test_recording_analysis_flow(self):
        audio = ca.synthesize_audio([(0, 4, "对方", "报价 30000 元")])
        out = self.dispatch("录音分析",
                            extra={"media_bytes": audio,
                                   "media_type": "voice"}).text
        self.assertIn("通话纪要", out)
        self.assertIn("30,000", out)
        listing = self.dispatch("通话纪要 列表").text
        self.assertIn("call-", listing)

    def test_recording_without_audio_prompts(self):
        out = self.dispatch("录音分析").text
        self.assertIn("录音文件", out)

    def test_keywords_command(self):
        out = self.dispatch("通话关键词 添加 回款").text
        self.assertIn("回款", out)
        out = self.dispatch("通话关键词 删除 回款").text
        self.assertNotIn("回款", out)

    def test_public_user_gets_pro_card(self):
        ctx = Context(sender="guest",
                      turn=MergedTurn(sender="guest", messages=[
                          QueuedMessage(msg_id="1", sender="guest",
                                        text="录音分析")]),
                      data_dir=self.tmp.name, licenses=self.licenses,
                      is_public=True)
        out = self.router.dispatch(ctx).text
        self.assertIn("Pro 功能", out)


class TestFileAudioSource(unittest.TestCase):
    def test_poll_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "frames.bin")
            src = ca.FileAudioSource(path, frame_bytes=4)
            self.assertEqual(src.poll(), [])
            with open(path, "wb") as fh:
                fh.write(b"0123456789")
            self.assertEqual(src.poll(), [b"0123", b"4567"])
            with open(path, "ab") as fh:
                fh.write(b"abcd")
            self.assertEqual(src.poll(), [b"89ab"])


if __name__ == "__main__":
    unittest.main()
