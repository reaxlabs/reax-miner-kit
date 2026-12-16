import pathlib
import subprocess
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestTeeGuestServing(unittest.TestCase):
    def test_sn92_serving_uses_non_overlapping_podman_network_and_vllm_cc_flag(self):
        script = REPO_ROOT / "tee" / "guest" / "sn92-serving"
        text = script.read_text(encoding="utf-8")
        res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("podman network exists sn92-local", text)
        self.assertIn("--subnet 10.89.0.0/24 sn92-local", text)
        self.assertIn("--network sn92-local", text)
        self.assertIn("-e VLLM_USE_V2_MODEL_RUNNER=0", text)

    def test_tee_docs_document_podman_bridge_and_vllm_cc_flag(self):
        for rel in ("docs/TEE-OPERATOR.md", "tee/guest/RUNBOOK.md"):
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("sn92-local", text, msg=rel)
            self.assertIn("10.89.0.0/24", text, msg=rel)
            self.assertIn("10.88.0.0/16", text, msg=rel)
            self.assertIn("VLLM_USE_V2_MODEL_RUNNER=0", text, msg=rel)


if __name__ == "__main__":
    unittest.main()
