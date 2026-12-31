"""Where the hosted service keeps its vault: the disk in production, a scratch folder in PR previews."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
from start import RUNTIME, runtime_root

MOUNTED = [f"36 35 98:0 / {RUNTIME} rw,noatime master:1 - ext4 /dev/sdb rw"]
UNMOUNTED = ["36 35 98:0 / / rw,noatime master:1 - overlay overlay rw"]


class RuntimeRootTests(unittest.TestCase):
    def test_production_uses_the_mounted_disk(self):
        self.assertEqual(runtime_root(MOUNTED, {}), RUNTIME)

    def test_production_without_the_disk_refuses_to_start(self):
        with self.assertRaisesRegex(RuntimeError, "Mount the sandbox disk"):
            runtime_root(UNMOUNTED, {})
        with self.assertRaisesRegex(RuntimeError, "Mount the sandbox disk"):
            runtime_root(UNMOUNTED, {"IS_PULL_REQUEST": "false"})

    def test_pull_request_preview_without_a_disk_uses_a_scratch_folder(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = runtime_root(UNMOUNTED, {"IS_PULL_REQUEST": "true"}, scratch_parent=scratch)
            self.assertNotEqual(root, RUNTIME)
            self.assertTrue(root.is_dir())
            self.assertEqual(root.parent, Path(scratch))

    def test_pull_request_preview_with_a_disk_still_uses_the_disk(self):
        self.assertEqual(runtime_root(MOUNTED, {"IS_PULL_REQUEST": "true"}), RUNTIME)


if __name__ == "__main__":
    unittest.main()
