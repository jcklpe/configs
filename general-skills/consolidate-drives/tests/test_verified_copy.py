from argparse import Namespace
from contextlib import redirect_stdout
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verified_copy.py"
SPEC = importlib.util.spec_from_file_location("verified_copy", SCRIPT)
copy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(copy)


@unittest.skipUnless(sys.platform in ("linux", "darwin"), "requires Linux or macOS")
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
            "journal": None, "allow_atime_updates": sys.platform == "darwin",
            "accept_keeper_metadata": [], "retain_partial": [], **options,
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
        if sys.platform == "linux":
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

        def corrupt(source, target, **_kwargs):
            os.fchmod(target.fileno(), stat.S_IMODE(os.fstat(source.fileno()).st_mode))
            target.write(b"wrong")

        with patch.object(copy, "transfer_payload", side_effect=corrupt):
            with self.assertRaisesRegex(copy.CopyError, "Staged checksum mismatch"):
                self.apply(plan)
        self.assertFalse((self.target / "placed/one").exists())
        self.assertEqual(list((self.target / "placed").iterdir()), [])

    def test_space_loss_then_retry(self):
        plan = self.plan()
        original = copy.transfer_payload

        def full(source, target, **kwargs):
            if os.pread(source.fileno(), 1, 0) == b"s":
                target.write(b"partial")
                raise OSError(errno.ENOSPC, "test disk full")
            original(source, target, **kwargs)

        with patch.object(copy, "transfer_payload", side_effect=full):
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
        # A new APFS inode may have a different birth time even after our verified copy.
        acceptance = new_plan["unresolved_keeper_metadata"]
        reviewed_plan = self.plan(accept_keeper_metadata=acceptance)
        self.assertEqual(self.apply(reviewed_plan, journal="retry.jsonl",
                                    accept_keeper_metadata=acceptance), 0)
        self.assertEqual((self.target / "two").read_bytes(), b"second")

    def test_destination_appears_during_copy(self):
        plan = self.plan()
        original = copy.stage
        late = self.target / "placed/one"

        def race(row, source, output, **options):
            result = original(row, source, output, **options)
            late.write_bytes(b"new occupant")
            return result

        with patch.object(copy, "stage", side_effect=race):
            with self.assertRaises(FileExistsError):
                self.apply(plan)
        self.assertEqual(late.read_bytes(), b"new occupant")
        self.assertEqual(self.one.read_bytes(), b"first")
        self.assertFalse((self.target / "two").exists())

    def test_staged_payload_change_blocks_publication(self):
        for method, error in (("stage", "Staged checksum mismatch"),
                              ("verify_path", "Staged file changed before publication")):
            with self.subTest(after=method):
                original = getattr(copy, method)
                plan = self.plan()
                journal_path = self.root / f"{method}.jsonl"

                def mutate_staged_file(*args, **options):
                    result = original(*args, **options)
                    [partial] = (self.target / "placed").glob("*.part")
                    before = partial.stat()
                    partial.write_bytes(b"other")
                    os.utime(partial, ns=(before.st_atime_ns, before.st_mtime_ns))
                    after = partial.stat()
                    self.assertEqual((before.st_ino, before.st_size, before.st_mtime_ns),
                                     (after.st_ino, after.st_size, after.st_mtime_ns))
                    return result

                with patch.object(copy, method, side_effect=mutate_staged_file):
                    with self.assertRaisesRegex(copy.CopyError, error):
                        self.apply(plan, journal=journal_path.name)
                self.assertEqual(list((self.target / "placed").iterdir()), [])
                self.assertEqual(self.one.read_bytes(), b"first")
                events = [json.loads(line)["event"] for line in journal_path.read_text().splitlines()]
                self.assertEqual(events, ["plan", "started"])

    def test_publication_guard_blocks_path_writer(self):
        os.chmod(self.one, 0o640)
        if sys.platform == "darwin":
            subprocess.run(["chmod", "+a", "everyone allow write", str(self.one)], check=True)
        plan = self.plan()
        original_link = copy.os.link

        def race_before_link(source, destination, **options):
            if destination == "one":
                staged = self.target / "placed" / source
                with self.assertRaises(PermissionError):
                    staged.write_bytes(b"other")
            return original_link(source, destination, **options)

        with patch.object(copy.os, "link", side_effect=race_before_link):
            self.assertEqual(self.apply(plan), 0)
        destination = self.target / "placed/one"
        self.assertEqual(destination.read_bytes(), b"first")
        self.assertEqual(destination.stat().st_mode & 0o777, 0o640)
        if sys.platform == "darwin":
            expected_native = plan["files"][0]["source_state"]["metadata"]["native"]
            dest_fd = os.open(destination, os.O_RDONLY)
            try:
                self.assertEqual(copy.darwin_metadata(dest_fd), expected_native)
            finally:
                os.close(dest_fd)
        events = [json.loads(line)["event"] for line in (self.root / "apply.jsonl").read_text().splitlines()]
        self.assertIn("complete", events)

    def test_preopened_writer_change_during_publication_is_rolled_back(self):
        os.chmod(self.one, 0o640)
        plan = self.plan()
        journal = self.root / "preopened-writer.jsonl"
        original_open = copy.os.open
        original_link = copy.os.link
        writer_fds = []

        def capture_staged_writer(path, flags, *args, **options):
            fd = original_open(path, flags, *args, **options)
            if isinstance(path, str) and copy.PARTIAL_NAME.fullmatch(path):
                writer_fds.append(original_open(path, os.O_WRONLY, dir_fd=options["dir_fd"]))
            return fd

        def race_after_link(source, destination, **options):
            result = original_link(source, destination, **options)
            [writer_fd] = writer_fds
            os.lseek(writer_fd, 0, os.SEEK_SET)
            os.write(writer_fd, b"other")
            return result

        try:
            with patch.object(copy.os, "open", side_effect=capture_staged_writer), \
                    patch.object(copy.os, "link", side_effect=race_after_link):
                with self.assertRaisesRegex(copy.CopyError, "Published checksum mismatch"):
                    self.apply(plan, journal=journal.name)
        finally:
            for fd in writer_fds:
                os.close(fd)
        self.assertFalse((self.target / "placed/one").exists())
        self.assertEqual(list(self.target.rglob("*.part")), [])
        self.assertEqual(self.one.read_bytes(), b"first")
        events = [json.loads(line)["event"] for line in journal.read_text().splitlines()]
        self.assertEqual(events, ["plan", "started"])

    def test_process_exits_after_writing_partial_file(self):
        plan = self.plan()
        program = """
import importlib.util
import os
import sys

def interrupt(_source, target):
    target.write(b"unfinished")
    target.flush()
    os.fsync(target.fileno())
    os._exit(93)

spec = importlib.util.spec_from_file_location("verified_copy", sys.argv[1])
copy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(copy)
copy.transfer_payload = interrupt
sys.argv = sys.argv[1:]
sys.exit(copy.main())
"""
        result = subprocess.run([
            sys.executable, "-c", program, str(SCRIPT), str(self.source),
            str(self.target), str(self.routes), "--reserve-bytes", "0", "--apply",
            "--expect", plan["fingerprint"], "--journal", str(self.root / "interrupted.jsonl"),
            *(["--allow-atime-updates"] if sys.platform == "darwin" else []),
        ], capture_output=True)
        self.assertEqual(result.returncode, 93, result.stderr)
        [partial] = (self.target / "placed").iterdir()
        self.assertTrue(partial.name.endswith(".part"))
        events = [json.loads(line) for line in (self.root / "interrupted.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1]["temporary"], partial.name)
        self.assertEqual(events[-1]["destination"], "placed/one")
        self.assertFalse((self.target / "placed/one").exists())
        partial_path = f"placed/{partial.name}"
        retry = self.plan()
        self.assertEqual([entry["path"] for entry in retry["stale_partials"]], [partial_path])
        with self.assertRaisesRegex(copy.CopyError, "Unreviewed partials"):
            self.apply(retry, journal="blocked.jsonl")
        self.assertFalse((self.root / "blocked.jsonl").exists())
        approved = self.plan(retain_partial=[partial_path])
        self.assertEqual(self.apply(approved, journal="fresh.jsonl", retain_partial=[partial_path]), 0)
        applied = [json.loads(line) for line in (self.root / "fresh.jsonl").read_text().splitlines()]
        self.assertEqual(applied[0]["retained_partials"], [partial_path])
        self.assertEqual(applied[-1]["event"], "complete")
        self.assertEqual(applied[-1]["retained_partials"], 1)
        self.assertEqual((self.target / "placed/one").read_bytes(), b"first")
        self.assertEqual(partial.read_bytes(), b"unfinished")

    def test_partial_appearing_during_apply_prevents_completion(self):
        plan = self.plan()
        partial = self.target / (".verified-copy-" + "a" * 32 + ".part")
        original = copy.stage

        def add_partial(*args, **options):
            result = original(*args, **options)
            partial.write_bytes(b"unreviewed")
            return result

        with patch.object(copy, "stage", side_effect=add_partial):
            with self.assertRaisesRegex(copy.CopyError, "Partial inventory changed"):
                self.apply(plan)
        journal = [json.loads(line) for line in (self.root / "apply.jsonl").read_text().splitlines()]
        self.assertNotIn("complete", [entry["event"] for entry in journal])
        self.assertEqual(partial.read_bytes(), b"unreviewed")
        self.assertEqual((self.target / "two").read_bytes(), b"second")

    def test_symlink_parent_is_refused(self):
        (self.target / "placed").symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(OSError):
            self.plan()
        self.assertEqual(self.one.read_bytes(), b"first")

    def test_equal_payload_reports_different_mtime(self):
        keeper = self.target / "two"
        keeper.write_bytes(self.two.read_bytes())
        os.utime(keeper, ns=(100_000_000_000, 200_000_000_000))
        plan = self.plan()
        row = plan["files"][1]
        self.assertEqual(row["action"], "already-present")
        self.assertEqual(row["metadata_differences"]["mtime_ns"]["destination"], 200_000_000_000)
        self.assertEqual(plan["unresolved_keeper_metadata"], ["two"])
        with self.assertRaisesRegex(copy.CopyError, "Keeper metadata differs"):
            self.apply(plan)
        self.assertFalse((self.target / "placed").exists())
        reviewed = self.plan(accept_keeper_metadata=["two"])
        self.assertNotEqual(plan["fingerprint"], reviewed["fingerprint"])
        self.assertEqual(self.apply(reviewed, accept_keeper_metadata=["two"]), 0)
        self.assertEqual(keeper.stat().st_mtime_ns, 200_000_000_000)
        self.assertIn("birthtime", row["source_state"]["metadata"])
        self.assertEqual(copy.birthtime_value(SimpleNamespace(st_birthtime=1700000000.25)), {
            "value": 1700000000.25, "unit": "seconds-float", "precision": "runtime floating-point seconds",
        })
        self.assertEqual(copy.birthtime_value(SimpleNamespace(st_birthtime_ns=1234567891))["value"], 1234567891)
        self.assertIsNone(copy.birthtime_value(SimpleNamespace()))

    def test_live_capacity_loss(self):
        plan = self.plan()
        block = 4096
        enough = (block, 4096 * 100, 100)
        full = (block, 0, 0)
        with patch.object(copy, "available_space", side_effect=[enough, enough, full]):
            with self.assertRaisesRegex(copy.CopyError, "space or inode budget changed"):
                self.apply(plan)
        self.assertEqual((self.target / "placed/one").read_bytes(), b"first")
        self.assertFalse((self.target / "two").exists())

    def test_quota_error_preserves_source_and_final_name(self):
        plan = self.plan()
        with patch.object(copy, "transfer_payload", side_effect=OSError(errno.EDQUOT, "fixture quota")):
            with self.assertRaises(OSError) as failure:
                self.apply(plan)
        self.assertEqual(failure.exception.errno, errno.EDQUOT)
        self.assertEqual(self.one.read_bytes(), b"first")
        self.assertFalse((self.target / "placed/one").exists())
        self.assertIn("not independently queried", plan["capacity"]["quota"])

    def test_partial_scan_scope_and_linux_directory_atime(self):
        included = self.target / "placed"
        unrelated = self.target / "unrelated"
        included.mkdir()
        unrelated.mkdir()
        name = ".verified-copy-" + "a" * 32 + ".part"
        for parent in (included, unrelated):
            (parent / name).write_bytes(b"recoverable")
        old_atime = 123_000_000_000
        os.utime(included, ns=(old_atime, old_atime))
        plan = self.plan()
        self.assertEqual([row["path"] for row in plan["stale_partials"]], [f"placed/{name}"])
        if sys.platform == "linux":
            self.assertEqual(included.stat().st_atime_ns, old_atime)
        self.assertEqual((unrelated / name).read_bytes(), b"recoverable")

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS")
    def test_darwin_denies_unapproved_access_time_updates(self):
        with self.assertRaisesRegex(copy.CopyError, "--allow-atime-updates"):
            self.plan(allow_atime_updates=False)
        plan = self.plan()
        self.assertIn("may update access times", plan["read_access"])
        self.assertTrue(plan["allow_atime_updates"])
        with self.assertRaisesRegex(copy.CopyError, "--allow-atime-updates"):
            self.apply(plan, allow_atime_updates=False)
        self.assertFalse((self.target / "placed").exists())

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS")
    def test_darwin_copies_and_independently_verifies_native_metadata(self):
        resource_fork = b"test resource fork"
        subprocess.run(["xattr", "-w", "org.example.fixture", "example", str(self.one)], check=True)
        with open(str(self.one) + "/..namedfork/rsrc", "wb") as fork:
            fork.write(resource_fork)
        subprocess.run(["chmod", "+a", "everyone allow readattr", str(self.one)], check=True)
        plan = self.plan()
        source_metadata = plan["files"][0]["source_state"]["metadata"]
        self.assertIn("org.example.fixture", source_metadata["native"]["xattrs"])
        self.assertIn("com.apple.ResourceFork", source_metadata["native"]["xattrs"])
        self.assertGreater(source_metadata["native"]["acl_bytes"], 0)
        self.assertEqual(self.apply(plan), 0)
        dest = self.target / "placed/one"
        self.assertEqual(subprocess.check_output(["xattr", "-p", "org.example.fixture", str(dest)]).strip(), b"example")
        with open(str(dest) + "/..namedfork/rsrc", "rb") as fork:
            self.assertEqual(fork.read(), resource_fork)
        self.assertIn("everyone allow readattr", subprocess.check_output(["ls", "-le", str(dest)], text=True))
        self.assertEqual(self.plan()["files"][0]["action"], "already-present")

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS")
    def test_darwin_rejects_missing_native_metadata_before_publication(self):
        subprocess.run(["xattr", "-w", "org.example.fixture", "lost", str(self.one)], check=True)
        plan = self.plan()

        def copy_bytes_only(source, output):
            copy.shutil.copyfileobj(source, output)
            os.fchmod(output.fileno(), stat.S_IMODE(os.fstat(source.fileno()).st_mode))

        with patch.object(copy, "transfer_payload", side_effect=copy_bytes_only):
            with self.assertRaisesRegex(copy.CopyError, "could not preserve native"):
                self.apply(plan)
        self.assertFalse((self.target / "placed/one").exists())
        self.assertTrue(self.one.exists())

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS")
    def test_darwin_nonzero_file_flags_block_the_dry_run_plan(self):
        stat_flag = stat.UF_HIDDEN
        os.chflags(self.one, stat_flag)
        self.addCleanup(os.chflags, self.one, 0)
        plan = self.plan()
        self.assertEqual(plan["files"][0]["source_state"]["metadata"]["flags"], stat_flag)
        self.assertIn("flags", plan["files"][0]["blockers"][0])
        with self.assertRaisesRegex(copy.CopyError, "unsupported metadata"):
            self.apply(plan)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_report_and_reject_inode_shortage(self):
        with patch.object(copy, "available_space", return_value=(4096, 4096 * 100, 2)):
            plan = self.plan()
            self.assertEqual(plan["capacity"]["available_inodes"], 2)
            self.assertEqual(plan["capacity"]["shortfall_inodes"], 1)
            self.assertEqual(plan["capacity"]["fitting_copy_prefix"], 1)
            with self.assertRaisesRegex(copy.CopyError, "space or inodes"):
                self.apply(plan)
        self.assertEqual(list(self.target.iterdir()), [])

    @unittest.skipUnless(sys.platform == "linux", "requires Linux")
    def test_linux_atime_suppression_failure_requires_opt_in(self):
        original_open = os.open

        def restrictive_open(name, flags, *args, **options):
            if flags & os.O_NOATIME:
                raise PermissionError(errno.EPERM, "fixture without O_NOATIME permission")
            return original_open(name, flags, *args, **options)

        with patch.object(copy.os, "open", side_effect=restrictive_open):
            with self.assertRaisesRegex(copy.CopyError, "--allow-atime-updates"):
                self.plan()
            self.assertTrue(self.plan(allow_atime_updates=True)["allow_atime_updates"])

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS")
    def test_darwin_equal_payload_reports_native_metadata_difference(self):
        keeper = self.target / "two"
        keeper.write_bytes(self.two.read_bytes())
        subprocess.run(["xattr", "-w", "org.example.fixture", "source only", str(self.two)], check=True)
        row = self.plan()["files"][1]
        self.assertEqual(row["action"], "already-present")
        differences = row["metadata_differences"]["native"]
        self.assertIn("org.example.fixture", differences["source"]["xattrs"])
        self.assertNotIn("org.example.fixture", differences["destination"]["xattrs"])

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS")
    def test_darwin_source_metadata_changes_block_publication(self):
        attribute = "org.example.stability"
        original_transfer = copy.transfer_payload
        original_stage = copy.stage

        def update_attribute(value):
            subprocess.run(["xattr", "-w", attribute, value, str(self.one)], check=True)

        for label, function, original in (("during-copy", "transfer_payload", original_transfer),
                                           ("after-staging", "stage", original_stage)):
            with self.subTest(phase=label):
                update_attribute("original")
                plan = self.plan()

                def change_metadata(*args, **options):
                    result = original(*args, **options)
                    update_attribute("changed")
                    return result

                with patch.object(copy, function, side_effect=change_metadata):
                    with self.assertRaisesRegex(copy.CopyError, "Native metadata changed"):
                        self.apply(plan, journal=f"{label}.jsonl")
                self.assertFalse((self.target / "placed/one").exists())
                self.assertEqual(self.one.read_bytes(), b"first")
                events = (self.root / f"{label}.jsonl").read_text().splitlines()
                self.assertEqual([json.loads(line)["event"] for line in events], ["plan", "started"])

    def test_source_mutation_during_copy_cannot_publish(self):
        plan = self.plan()
        original = copy.transfer_payload

        def change_source(source, output):
            original(source, output)
            self.one.write_bytes(b"other")

        with patch.object(copy, "transfer_payload", side_effect=change_source):
            with self.assertRaisesRegex(copy.CopyError, "Source changed during copy"):
                self.apply(plan)
        self.assertFalse((self.target / "placed/one").exists())
        self.assertEqual(self.one.read_bytes(), b"other")
