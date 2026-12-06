#!/usr/bin/env python3
"""Copy explicitly mapped regular files after a fingerprinted dry run."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import uuid

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
DEFAULT_RESERVE = 64 * 1024 * 1024


class CopyError(Exception):
    pass


def path_parts(value):
    if not isinstance(value, str) or "\0" in value:
        raise CopyError(f"Invalid relative path: {value!r}")
    parts = tuple(value.split("/"))
    if any(part in ("", ".", "..") for part in parts):
        raise CopyError(f"Invalid relative path: {value!r}")
    return parts


def directory_id(info):
    return info.st_dev, info.st_ino


def file_id(info):
    return (*directory_id(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            stat.S_IMODE(info.st_mode))


@contextmanager
def directory(root_fd, parts, *, create=False):
    fd = os.dup(root_fd)
    device = os.fstat(root_fd).st_dev
    try:
        for part in parts:
            try:
                child = os.open(part, DIRECTORY, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
                child = os.open(part, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
            if os.fstat(fd).st_dev != device:
                raise CopyError(f"Unexpected filesystem below root: {'/'.join(parts)!r}")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def regular(root_fd, parts):
    with directory(root_fd, parts[:-1]) as parent:
        mount_flags = os.fstatvfs(parent).f_flag
        if mount_flags & (os.ST_RDONLY | getattr(os, "ST_NOATIME", 0)):
            flags = READ_FILE
        else:
            flags = READ_FILE | os.O_NOATIME
        fd = os.open(parts[-1], flags, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_dev != os.fstat(root_fd).st_dev:
                raise CopyError(f"Expected a regular file on the selected filesystem: {'/'.join(parts)!r}")
            yield stream, info


def snapshot(root_fd, parts):
    with regular(root_fd, parts) as (stream, info):
        identity = file_id(info)
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        if file_id(os.fstat(stream.fileno())) != identity:
            raise CopyError(f"File changed during hashing: {'/'.join(parts)!r}")
    with regular(root_fd, parts) as (_, current):
        if file_id(current) != identity:
            raise CopyError(f"File path changed during hashing: {'/'.join(parts)!r}")
    return {"identity": identity, "sha256": checksum}


def read_routes(path):
    rows = json.loads(path.read_text())
    if not isinstance(rows, list) or not rows:
        raise CopyError("Routes must be a nonempty JSON array.")
    routes = []
    destinations = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"source", "destination"}:
            raise CopyError("Each route needs exactly a source and a destination.")
        source, dest = path_parts(row["source"]), path_parts(row["destination"])
        if dest in destinations:
            raise CopyError(f"Multiple routes name the same destination: {row['destination']!r}")
        destinations.add(dest)
        routes.append((source, dest))
    if any(path[:size] in destinations for path in destinations for size in range(1, len(path))):
        raise CopyError("A proposed destination file is also a parent directory in the plan.")
    return routes


def check_roots(root_paths, root_fds):
    for path, fd in zip(root_paths, root_fds):
        current = path.stat(follow_symlinks=False)
        if not stat.S_ISDIR(current.st_mode) or directory_id(current) != directory_id(os.fstat(fd)):
            raise CopyError(f"Root or mount changed: {path}")


def inspect(route, source_fd, dest_fd):
    source, dest = route
    expected = snapshot(source_fd, source)
    try:
        keeper = snapshot(dest_fd, dest)
    except FileNotFoundError:
        keeper = None
    action = "copy"
    if keeper is not None:
        action = "already-present" if keeper["sha256"] == expected["sha256"] else "collision"
    return {"source": "/".join(source), "destination": "/".join(dest), "action": action,
            "source_state": expected, "destination_state": keeper}


def budget(rows, dest_fd, reserve):
    space = os.fstatvfs(dest_fd)
    block = space.f_frsize or space.f_bsize
    free = space.f_bavail * block
    missing_dirs = set()
    checked_dirs = set()
    required_bytes = required_entries = 0
    fitting = 0
    for row in rows:
        if row["action"] != "copy":
            continue
        parts = path_parts(row["destination"])
        for length in range(1, len(parts)):
            parent = parts[:length]
            if parent in checked_dirs:
                continue
            checked_dirs.add(parent)
            try:
                with directory(dest_fd, parent):
                    pass
            except FileNotFoundError:
                missing_dirs.add(parent)
        size = row["source_state"]["identity"][2]
        required_entries += 1
        required_bytes += ((size + block - 1) // block + 1) * block
        peak = required_bytes + len(missing_dirs) * block
        entries = required_entries + len(missing_dirs)
        if peak + reserve <= free and (not space.f_files or entries <= space.f_favail):
            fitting += 1
    entries = required_entries + len(missing_dirs)
    peak = required_bytes + len(missing_dirs) * block
    return {"available_bytes": free, "estimated_additional_bytes": peak, "reserve_bytes": reserve,
            "available_inodes": space.f_favail if space.f_files else None,
            "planned_new_entries": entries, "fitting_copy_prefix": fitting,
            "shortfall_bytes": max(0, peak + reserve - free) if required_entries else 0,
            "fits": fitting == required_entries}


def durable_record(journal, event, row, **details):
    record = {"event": event, **row, **details}
    journal.write(json.dumps(record, ensure_ascii=True) + "\n")
    journal.flush()
    os.fsync(journal.fileno())


def verify_source(source_fd, parts, expected):
    with regular(source_fd, parts) as (_, info):
        if file_id(info) != expected:
            raise CopyError(f"Source changed: {'/'.join(parts)!r}")


def stage(row, source_fd, output):
    source = path_parts(row["source"])
    expected = row["source_state"]
    with regular(source_fd, source) as (stream, info):
        if file_id(info) != expected["identity"]:
            raise CopyError(f"Source changed: {row['source']!r}")
        shutil.copyfileobj(stream, output, length=1024 * 1024)
        output.flush()
        output.seek(0)
        if hashlib.file_digest(output, "sha256").hexdigest() != expected["sha256"]:
            raise CopyError(f"Staged checksum mismatch: {row['destination']!r}")
        if file_id(os.fstat(stream.fileno())) != expected["identity"]:
            raise CopyError(f"Source changed during copy: {row['source']!r}")
        fd = output.fileno()
        mode = stat.S_IMODE(info.st_mode) & 0o777
        os.fchmod(fd, mode)
        os.utime(fd, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.fsync(fd)
        staged = os.fstat(fd)
        if (staged.st_size, staged.st_mtime_ns, stat.S_IMODE(staged.st_mode)) != (
            info.st_size, info.st_mtime_ns, mode
        ):
            raise CopyError(f"Destination cannot preserve size, mtime, or mode: {row['destination']!r}")


def execute_copy(row, roots, fds, journal):
    source_fd, dest_fd = fds
    destination = path_parts(row["destination"])
    temporary = f".verified-copy-{uuid.uuid4().hex}.part"
    durable_record(journal, "started", row, temporary=temporary)
    with directory(dest_fd, destination[:-1], create=True) as parent:
        fd = os.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=parent)
        staged_id = directory_id(os.fstat(fd))
        try:
            with os.fdopen(fd, "w+b") as output:
                stage(row, source_fd, output)
            check_roots(roots, fds)
            verify_source(source_fd, path_parts(row["source"]), row["source_state"]["identity"])
            with directory(dest_fd, destination[:-1]) as current:
                if directory_id(os.fstat(current)) != directory_id(os.fstat(parent)):
                    raise CopyError(f"Destination parent changed: {row['destination']!r}")
                if directory_id(os.stat(temporary, dir_fd=current, follow_symlinks=False)) != staged_id:
                    raise CopyError(f"Staged file entry changed: {row['destination']!r}")
                os.link(temporary, destination[-1], src_dir_fd=current, dst_dir_fd=current,
                        follow_symlinks=False)
                published = os.stat(destination[-1], dir_fd=current, follow_symlinks=False)
                if directory_id(published) != staged_id:
                    raise CopyError(f"Published file entry changed: {row['destination']!r}")
                os.fsync(current)
        finally:
            try:
                info = os.stat(temporary, dir_fd=parent, follow_symlinks=False)
                if directory_id(info) == staged_id:
                    os.unlink(temporary, dir_fd=parent)
            except FileNotFoundError:
                pass
            os.fsync(parent)
    durable_record(journal, "verified", row)


def run(args):
    if not hasattr(os, "O_NOATIME"):
        raise CopyError("This executor requires Linux file APIs.")
    roots = tuple(path.resolve(strict=True) for path in (args.source, args.destination))
    if roots[0].is_relative_to(roots[1]) or roots[1].is_relative_to(roots[0]):
        raise CopyError("Source and destination roots must not overlap.")
    if args.apply:
        journal_path = args.journal.resolve()
        if any(journal_path.is_relative_to(root) for root in roots):
            raise CopyError("Keep the journal outside both data roots.")
    routes = read_routes(args.routes)
    with directory_context(roots[0]) as source_fd, directory_context(roots[1]) as dest_fd:
        fds = source_fd, dest_fd
        check_roots(roots, fds)

        def inspect_route(route):
            return inspect(route, *fds)

        if args.workers == 1:
            rows = list(map(inspect_route, routes))
        else:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                rows = list(pool.map(inspect_route, routes))
        check_roots(roots, fds)
        plan = {"roots": [str(path) for path in roots],
                "root_identities": [directory_id(os.fstat(fd)) for fd in fds],
                "reserve_bytes": args.reserve_bytes, "files": rows}
        token = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
        capacity = budget(rows, dest_fd, args.reserve_bytes)
        collisions = sum(row["action"] == "collision" for row in rows)
        print(json.dumps({**plan, "fingerprint": token, "capacity": capacity,
                          "collisions": collisions}, indent=2), flush=True)
        if not args.apply:
            return 0
        if token != args.expect:
            raise CopyError("Plan changed or fingerprint did not match. Review a fresh dry run.")
        if collisions or not capacity["fits"]:
            raise CopyError("Plan has a destination collision or exceeds available space or inodes.")
        pending = [row for row in rows if row["action"] == "copy"]
        remaining_bytes = capacity["estimated_additional_bytes"]
        remaining_entries = capacity["planned_new_entries"]
        with journal_path.open("x", encoding="utf-8") as journal:
            os.fchmod(journal.fileno(), 0o600)
            durable_record(journal, "plan", {"fingerprint": token, "roots": plan["roots"],
                                             "root_identities": plan["root_identities"]})
            for row in pending:
                check_roots(roots, fds)
                next_budget = budget([row], dest_fd, args.reserve_bytes)
                free_inodes = next_budget["available_inodes"]
                if (next_budget["available_bytes"] < remaining_bytes + args.reserve_bytes
                        or (free_inodes is not None and free_inodes < remaining_entries)):
                    raise CopyError("Destination space or inode budget changed. Review the remaining batch.")
                execute_copy(row, roots, fds, journal)
                remaining_bytes -= next_budget["estimated_additional_bytes"]
                remaining_entries -= next_budget["planned_new_entries"]
            for row in rows:
                if row["action"] == "already-present":
                    check_roots(roots, fds)
                    verify_source(source_fd, path_parts(row["source"]), row["source_state"]["identity"])
                    verify_source(dest_fd, path_parts(row["destination"]), row["destination_state"]["identity"])
                    durable_record(journal, "already-present", row)
            durable_record(journal, "complete", {"copied": len(pending),
                                                 "already_present": len(rows) - len(pending)})
    return 0


@contextmanager
def directory_context(path):
    fd = os.open(path, DIRECTORY)
    try:
        yield fd
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("routes", type=Path)
    parser.add_argument("--reserve-bytes", type=int, default=DEFAULT_RESERVE)
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expect", help="Fingerprint of the reviewed dry run")
    parser.add_argument("--journal", type=Path, help="New journal outside both data roots")
    args = parser.parse_args()
    if args.reserve_bytes < 0:
        parser.error("--reserve-bytes must be nonnegative")
    if (args.apply and not (args.expect and args.journal)) or (
        not args.apply and (args.expect or args.journal)
    ):
        parser.error("--apply requires both --expect and --journal")
    try:
        return run(args)
    except (CopyError, OSError, ValueError) as error:
        print(f"Verified copy stopped: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
