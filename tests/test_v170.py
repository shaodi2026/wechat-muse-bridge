import unittest
from wechat_muse_bridge.setup_wizard import SetupWizard, STEPS

class TestWizard(unittest.TestCase):
    def test_flow(self):
        w=SetupWizard(); s=w.start("u1")
        self.assertIn("第1步", s); self.assertIn("托管", s)
        self.assertIn("第2步", w.advance("u1","好了"))
        self.assertIn("第3步", w.advance("u1","好了"))
        self.assertIn("gsk_", w.advance("u1","好了"))
    def test_managed(self):
        w=SetupWizard(); w.start("u1")
        self.assertIn("托管", w.advance("u1","托管"))
        self.assertFalse(w.is_active("u1"))
    def test_key_detect(self):
        w=SetupWizard()
        self.assertTrue(w.looks_like_key("gsk_"+"a"*30))
        self.assertFalse(w.looks_like_key("hello"))
    def test_steps_count(self): self.assertEqual(len(STEPS),6)
if __name__=="__main__": unittest.main()
