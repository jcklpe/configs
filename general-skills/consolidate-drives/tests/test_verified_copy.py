from argparse import Namespace
from contextlib import redirect_stdout
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verified_copy.py"
SPEC = importlib.util.spec_from_file_location("verified_copy", SCRIPT)
copy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(copy)


@unittest.skipUnless(hasattr(os, "O_NOATIME"), "requires Linux file APIs")
class VerifiedCopyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.target = self.root / "target"
        self.source.mkdir()
        self.target.mkdir()
        self.one = self.source / "one"
        self.two = self.source / "two"
        self.one.write_bytes(b"first")
        self.two.write_bytes(b"second")
        self.routes = self.root / "routes.json"
        self.routes.write_text(json.dumps([
            {"source": "one", "destination": "placed/one"},
            {"source": "two", "destination": "two"},
        ]))

    def arguments(self, **options):
        return Namespace(**{
            "source": self.source, "destination": self.target, "routes": self.routes,
            "reserve_bytes": 0, "workers": 2, "apply": False, "expect": None,
            "journal": None, **options,
        })

    def plan(self, **options):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(copy.run(self.arguments(**options)), 0)
        return json.loads(output.getvalue())

    def apply(self, plan, journal="apply.jsonl", **options):
        with redirect_stdout(io.StringIO()):
            return copy.run(self.arguments(apply=True, expect=plan["fingerprint"],
                                           journal=self.root / journal, **options))

    def test_dry_run_and_copy(self):
        os.chmod(self.one, 0o640)
        os.utime(self.one, ns=(123_000_000_000, 456_123_000_000))
        metadata = self.one.stat()
        plan = self.plan()
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual(self.one.stat().st_atime_ns, metadata.st_atime_ns)
        self.assertFalse((self.root / "apply.jsonl").exists())
        self.assertEqual(self.apply(plan), 0)
        dest = self.target / "placed/one"
        self.assertEqual(dest.read_bytes(), b"first")
        self.assertEqual(dest.stat().st_mode & 0o777, 0o640)
        self.assertEqual(dest.stat().st_mtime_ns, metadata.st_mtime_ns)
        self.assertEqual(self.one.read_bytes(), b"first")
        self.assertEqual(self.two.read_bytes(), b"second")

    def test_capacity_preflight(self):
        reserve_bytes = 10**18
        plan = self.plan(reserve_bytes=reserve_bytes)
        self.assertFalse(plan["capacity"]["fits"])
        self.assertGreater(plan["capacity"]["shortfall_bytes"], 0)
        with self.assertRaisesRegex(copy.CopyError, "space or inodes"):
            self.apply(plan, reserve_bytes=reserve_bytes)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_different_content_at_destination(self):
        unrelated = self.target / "two"
        unrelated.write_bytes(b"untouched")
        plan = self.plan()
        self.assertEqual(plan["collisions"], 1)
        with self.assertRaisesRegex(copy.CopyError, "collision"):
            self.apply(plan)
        self.assertEqual(unrelated.read_bytes(), b"untouched")
        self.assertFalse((self.target / "placed").exists())

    def test_source_changed_after_dry_run(self):
        plan = self.plan()
        self.one.write_bytes(b"other")
        with self.assertRaisesRegex(copy.CopyError, "Plan changed"):
            self.apply(plan)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_corrupt_staged_data_cannot_publish(self):
        plan = self.plan()

        def corrupt(_source, target, **_kwargs):
            target.write(b"wrong")

        with patch.object(copy.shutil, "copyfileobj", side_effect=corrupt):
            with self.assertRaisesRegex(copy.CopyError, "Staged checksum mismatch"):
                self.apply(plan)
        self.assertFalse((self.target / "placed/one").exists())
        self.assertEqual(list((self.target / "placed").iterdir()), [])

    def test_space_loss_then_retry(self):
        plan = self.plan()
        original = copy.shutil.copyfileobj

        def full(source, target, **kwargs):
            if source.read(1) == b"s":
                target.write(b"partial")
                raise OSError(errno.ENOSPC, "test disk full")
            source.seek(0)
            original(source, target, **kwargs)

        with patch.object(copy.shutil, "copyfileobj", side_effect=full):
            with self.assertRaises(OSError) as failure:
                self.apply(plan)
        self.assertEqual(failure.exception.errno, errno.ENOSPC)
        self.assertEqual((self.target / "placed/one").read_bytes(), b"first")
        self.assertFalse((self.target / "two").exists())
        self.assertEqual(list(self.target.rglob("*.part")), [])
        self.assertEqual(self.two.read_bytes(), b"second")
        journal = [json.loads(line) for line in (self.root / "apply.jsonl").read_text().splitlines()]
        self.assertEqual([row["event"] for row in journal], ["plan", "started", "verified", "started"])
        new_plan = self.plan()
        self.assertEqual(new_plan["files"][0]["action"], "already-present")
        self.assertEqual(self.apply(new_plan, journal="retry.jsonl"), 0)
        self.assertEqual((self.target / "two").read_bytes(), b"second")

    def test_destination_appears_during_copy(self):
        plan = self.plan()
        original = copy.stage
        late = self.target / "placed/one"

        def race(row, source, output):
            original(row, source, output)
            late.write_bytes(b"new occupant")

        with patch.object(copy, "stage", side_effect=race):
            with self.assertRaises(FileExistsError):
                self.apply(plan)
        self.assertEqual(late.read_bytes(), b"new occupant")
        self.assertEqual(self.one.read_bytes(), b"first")
        self.assertFalse((self.target / "two").exists())

    def test_process_exits_after_writing_partial_file(self):
        plan = self.plan()
        program = """
import os
import runpy
import shutil
import sys

def interrupt(_source, target, **_options):
    target.write(b"unfinished")
    target.flush()
    os.fsync(target.fileno())
    os._exit(93)

shutil.copyfileobj = interrupt
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        result = subprocess.run([
            sys.executable, "-c", program, str(SCRIPT), str(self.source),
            str(self.target), str(self.routes), "--reserve-bytes", "0", "--apply",
            "--expect", plan["fingerprint"], "--journal", str(self.root / "interrupted.jsonl"),
        ], capture_output=True)
        self.assertEqual(result.returncode, 93, result.stderr)
        [partial] = (self.target / "placed").iterdir()
        self.assertTrue(partial.name.endswith(".part"))
        events = [json.loads(line) for line in (self.root / "interrupted.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1]["temporary"], partial.name)
        self.assertFalse((self.target / "placed/one").exists())
        self.assertEqual(self.apply(self.plan(), journal="fresh.jsonl"), 0)
        self.assertEqual((self.target / "placed/one").read_bytes(), b"first")
        self.assertEqual(partial.read_bytes(), b"unfinished")

    def test_symlink_parent_is_refused(self):
        (self.target / "placed").symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(OSError):
            self.plan()
        self.assertEqual(self.one.read_bytes(), b"first")
