#!/usr/bin/env python3
"""Copy explicitly mapped regular files after a fingerprinted dry run."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ctypes
import errno
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import uuid

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
DEFAULT_RESERVE = 64 * 1024 * 1024
PARTIAL_NAME = re.compile(r"\.verified-copy-[0-9a-f]{32}\.part\Z")
COPYFILE_ALL = 0x0F
ACL_TYPE_EXTENDED = 0x100
MAX_NATIVE_METADATA = 16 * 1024 * 1024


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


def birthtime_value(info):
    value = getattr(info, "st_birthtime_ns", None)
    if value is not None:
        return {"value": value, "unit": "ns", "precision": "runtime integer nanoseconds"}
    value = getattr(info, "st_birthtime", None)
    return None if value is None else {"value": value, "unit": "seconds-float", "precision": "runtime floating-point seconds"}


def file_id(info):
    return (*directory_id(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid,
            birthtime_value(info), getattr(info, "st_flags", None), info.st_nlink)


def stat_metadata(info):
    return {"mode": stat.S_IMODE(info.st_mode), "mtime_ns": info.st_mtime_ns,
            "uid": info.st_uid, "gid": info.st_gid, "birthtime": birthtime_value(info),
            "flags": getattr(info, "st_flags", None)}


def metadata_differences(source, destination):
    differences = {}
    for key, source_value in source.items():
        destination_value = destination.get(key)
        if source_value is not None and destination_value is not None and source_value != destination_value:
            differences[key] = {"source": source_value, "destination": destination_value}
    return differences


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


def open_for_read(parent, name, flags, allow_atime_updates):
    mount_flags = os.fstatvfs(parent).f_flag
    if mount_flags & (os.ST_RDONLY | getattr(os, "ST_NOATIME", 0)):
        return os.open(name, flags, dir_fd=parent)
    if hasattr(os, "O_NOATIME"):
        try:
            return os.open(name, flags | os.O_NOATIME, dir_fd=parent)
        except PermissionError:
            if not allow_atime_updates:
                raise CopyError(f"Cannot suppress access-time updates for {name!r}. Review --allow-atime-updates.")
    elif not allow_atime_updates:
        raise CopyError("Cannot suppress access-time updates on this mount. Review --allow-atime-updates.")
    return os.open(name, flags, dir_fd=parent)


@contextmanager
def regular(root_fd, parts, *, allow_atime_updates=False):
    with directory(root_fd, parts[:-1]) as parent:
        fd = open_for_read(parent, parts[-1], READ_FILE, allow_atime_updates)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_dev != os.fstat(root_fd).st_dev:
                raise CopyError(f"Expected a regular file on the selected filesystem: {'/'.join(parts)!r}")
            yield stream, info


def snapshot(root_fd, parts, *, allow_atime_updates=False):
    with regular(root_fd, parts, allow_atime_updates=allow_atime_updates) as (stream, info):
        identity = file_id(info)
        metadata = stat_metadata(info)
        if sys.platform == "darwin":
            metadata["native"] = darwin_metadata(stream.fileno())
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        if file_id(os.fstat(stream.fileno())) != identity:
            raise CopyError(f"File changed during hashing: {'/'.join(parts)!r}")
    with regular(root_fd, parts, allow_atime_updates=allow_atime_updates) as (_, current):
        if file_id(current) != identity:
            raise CopyError(f"File path changed during hashing: {'/'.join(parts)!r}")
    return {"identity": identity, "sha256": checksum, "metadata": metadata,
            "unavailable_metadata": [field for field, value in metadata.items() if value is None]}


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


def inspect(route, source_fd, dest_fd, *, allow_atime_updates=False):
    source, dest = route
    expected = snapshot(source_fd, source, allow_atime_updates=allow_atime_updates)
    try:
        keeper = snapshot(dest_fd, dest, allow_atime_updates=allow_atime_updates)
    except FileNotFoundError:
        keeper = None
    action = "copy"
    if keeper is not None:
        identical = (keeper["identity"][2], keeper["sha256"]) == (expected["identity"][2], expected["sha256"])
        action = "already-present" if identical else "collision"
    differences = (metadata_differences(expected["metadata"], keeper["metadata"])
                   if keeper is not None else None)
    blockers = []
    if action == "copy" and sys.platform == "darwin" and expected["metadata"]["flags"]:
        blockers.append("macOS file flags require separate handling")
    return {"source": "/".join(source), "destination": "/".join(dest), "action": action,
            "blockers": blockers,
            "source_state": expected, "destination_state": keeper,
            "metadata_differences": differences,
            "metadata_status": ("not-comparable; destination is absent" if keeper is None else
                                "checked metadata differs" if differences else "checked metadata matches"),
            "metadata_not_checked": ([] if sys.platform == "darwin" else
                                     ["ACLs", "extended attributes", "resource forks"])}


def available_space(dest_fd):
    space = os.fstatvfs(dest_fd)
    block = space.f_frsize or space.f_bsize
    return block, space.f_bavail * block, space.f_favail if space.f_files > 0 and space.f_favail >= 0 else None


def budget(rows, dest_fd, reserve):
    block, free, free_inodes = available_space(dest_fd)
    checked_dirs = set()
    charges = []
    required_bytes = required_entries = fitting = 0
    for row in rows:
        if row["action"] != "copy":
            continue
        parts = path_parts(row["destination"])
        new_dirs = 0
        for length in range(1, len(parts)):
            parent = parts[:length]
            if parent in checked_dirs:
                continue
            checked_dirs.add(parent)
            try:
                with directory(dest_fd, parent):
                    pass
            except FileNotFoundError:
                new_dirs += 1
        state = row["source_state"]
        entries = 1 + new_dirs
        size = state["identity"][2]
        native = state["metadata"].get("native", {})
        metadata_bytes = native.get("acl_bytes", 0) + sum(x["bytes"] for x in native.get("xattrs", {}).values())
        space = ((size + block - 1) // block + (metadata_bytes + block - 1) // block + entries) * block
        charges.append((space, entries))
        required_bytes += space
        required_entries += entries
        if required_bytes + reserve <= free and (free_inodes is None or required_entries <= free_inodes):
            fitting += 1
    return {
        "available_bytes": free, "estimated_additional_bytes": required_bytes, "reserve_bytes": reserve,
        "available_inodes": free_inodes, "planned_new_entries": required_entries,
        "fitting_copy_prefix": fitting,
        "shortfall_bytes": max(0, required_bytes + reserve - free) if charges else 0,
        "shortfall_inodes": max(0, required_entries - free_inodes) if free_inodes is not None else None,
        "quota": "not independently queried; apply stops on quota errors",
        "fits": fitting == len(charges),
    }, charges


def stale_partials(routes, dest_fd, *, allow_atime_updates=False):
    parents = sorted({destination[:-1] for _, destination in routes})
    found = []
    for parts in parents:
        try:
            with directory(dest_fd, parts) as parent:
                listing = open_for_read(parent, ".", DIRECTORY, allow_atime_updates)
                try:
                    names = sorted(os.listdir(listing))
                finally:
                    os.close(listing)
                for name in names:
                    if not PARTIAL_NAME.fullmatch(name):
                        continue
                    try:
                        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                    except FileNotFoundError as error:
                        raise CopyError(f"Partial changed during scan: {'/'.join((*parts, name))!r}") from error
                    found.append({"path": "/".join((*parts, name)),
                                  "kind": "regular file" if stat.S_ISREG(info.st_mode) else "non-regular entry",
                                  "size": info.st_size, "mtime_ns": info.st_mtime_ns,
                                  "identity": file_id(info)})
        except FileNotFoundError:
            continue
    return found


def durable_record(journal, event, row, **details):
    record = {"event": event, **row, **details}
    journal.write(json.dumps(record, ensure_ascii=True) + "\n")
    journal.flush()
    os.fsync(journal.fileno())


def verify_native(fd, expected, path):
    native = expected["metadata"].get("native")
    if native is not None and darwin_metadata(fd) != native:
        raise CopyError(f"Native metadata changed: {path!r}")


def sha256_fd(fd):
    digest = hashlib.sha256()
    offset = 0
    while True:
        block = os.pread(fd, 1024 * 1024, offset)
        if not block:
            return digest.hexdigest()
        digest.update(block)
        offset += len(block)


def verify_published_payload(fd, parent, name, expected_sha256, destination):
    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
    opened = os.fstat(fd)
    before_state = file_id(before)
    if not stat.S_ISREG(before.st_mode) or before_state != file_id(opened):
        raise CopyError(f"Published file entry changed: {destination!r}")
    if sha256_fd(fd) != expected_sha256:
        raise CopyError(f"Published checksum mismatch: {destination!r}")
    after = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if file_id(after) != before_state:
        raise CopyError(f"Published file changed during verification: {destination!r}")


def verify_published_metadata(fd, parent, name, expected, destination):
    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
    opened = os.fstat(fd)
    before_state = file_id(before)
    if not stat.S_ISREG(before.st_mode) or before_state != file_id(opened):
        raise CopyError(f"Published file entry changed: {destination!r}")
    actual = stat_metadata(before)
    metadata = expected["metadata"]
    fields = ("mode", "mtime_ns", "uid", "gid", "flags") if sys.platform == "darwin" else ("mode", "mtime_ns")
    mismatches = [field for field in fields if actual[field] != metadata[field]]
    if mismatches:
        raise CopyError(f"Published metadata mismatch ({', '.join(mismatches)}): {destination!r}")
    verify_native(fd, expected, destination)
    after = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if file_id(after) != before_state:
        raise CopyError(f"Published file changed during metadata verification: {destination!r}")


def remove_published_if_same(parent, name, staged_id, destination):
    try:
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    if directory_id(current) != staged_id:
        raise CopyError(f"Published path changed; left the replacement untouched: {destination!r}")
    os.unlink(name, dir_fd=parent)
    os.fsync(parent)


def verify_path(root_fd, parts, expected, *, allow_atime_updates=False):
    path = "/".join(parts)
    with regular(root_fd, parts, allow_atime_updates=allow_atime_updates) as (stream, _):
        fd = stream.fileno()
        verify_native(fd, expected, path)
        if file_id(os.fstat(fd)) != expected["identity"]:
            raise CopyError(f"File changed: {path!r}")


@lru_cache(maxsize=1)
def darwin_library():
    try:
        library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    except OSError as error:
        raise CopyError(f"Could not load macOS libSystem: {error}") from error
    signatures = {
        "fcopyfile": (ctypes.c_int, (ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)),
        "flistxattr": (ctypes.c_ssize_t, (ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int)),
        "fgetxattr": (ctypes.c_ssize_t, (ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int)),
        "acl_get_fd_np": (ctypes.c_void_p, (ctypes.c_int, ctypes.c_int)),
        "acl_to_text": (ctypes.c_void_p, (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ssize_t))),
        "acl_from_text": (ctypes.c_void_p, (ctypes.c_char_p,)),
        "acl_init": (ctypes.c_void_p, (ctypes.c_int,)),
        "acl_set_fd_np": (ctypes.c_int, (ctypes.c_int, ctypes.c_void_p, ctypes.c_int)),
        "acl_free": (ctypes.c_int, (ctypes.c_void_p,)),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(library, name)
        function.argtypes = arguments
        function.restype = result
    return library


def darwin_error(operation):
    code = ctypes.get_errno() or errno.EIO
    return OSError(code, os.strerror(code), operation)


def darwin_acl_text(library, fd):
    ctypes.set_errno(0)
    acl = library.acl_get_fd_np(fd, ACL_TYPE_EXTENDED)
    if not acl:
        if ctypes.get_errno() == errno.ENOENT:
            return b""
        raise darwin_error("acl_get_fd_np")
    try:
        length = ctypes.c_ssize_t()
        text = library.acl_to_text(acl, ctypes.byref(length))
        if not text:
            raise darwin_error("acl_to_text")
        try:
            return ctypes.string_at(text, length.value)
        finally:
            library.acl_free(text)
    finally:
        library.acl_free(acl)


def darwin_checked_bytes(read, label, limit):
    size = read(None, 0)
    if size < 0:
        raise darwin_error(label)
    if size > limit:
        raise CopyError(f"macOS metadata exceeds this executor's verification limit: {label}")
    if size == 0:
        return b""
    buffer = ctypes.create_string_buffer(size)
    length = read(buffer, size)
    if length < 0:
        raise darwin_error(label)
    if length != size:
        raise CopyError(f"macOS metadata changed while reading: {label}")
    return buffer.raw


def darwin_metadata(fd):
    library = darwin_library()
    acl = darwin_acl_text(library, fd)
    names = darwin_checked_bytes(lambda data, length: library.flistxattr(fd, data, length, 0),
                                 "extended attribute names", MAX_NATIVE_METADATA)
    remaining = MAX_NATIVE_METADATA - len(acl) - len(names)
    attributes = {}
    for name in names.rstrip(b"\0").split(b"\0") if names else ():
        value = darwin_checked_bytes(
            lambda data, length: library.fgetxattr(fd, name, data, length, 0, 0),
            os.fsdecode(name), remaining,
        )
        remaining -= len(value)
        attributes[os.fsdecode(name)] = {"sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value)}
    return {"acl_sha256": hashlib.sha256(acl).hexdigest(), "acl_bytes": len(acl), "xattrs": attributes}


def darwin_set_acl(fd, text):
    library = darwin_library()
    if text:
        acl = library.acl_from_text(text)
    else:
        acl = library.acl_init(0)
    if not acl:
        raise darwin_error("acl_from_text/acl_init")
    try:
        ctypes.set_errno(0)
        if library.acl_set_fd_np(fd, acl, ACL_TYPE_EXTENDED) != 0:
            raise darwin_error("acl_set_fd_np")
    finally:
        library.acl_free(acl)


def darwin_write_guard_acl(original):
    header, entries = original.split(b"\n", 1) if original else (b"!#acl 1", b"")
    if header != b"!#acl 1":
        raise CopyError("Unsupported macOS ACL text format for publication guard")
    deny = b"group:ABCDEFAB-CDEF-ABCD-EFAB-CDEF0000000C:everyone:12:deny:write\n"
    return header + b"\n" + deny + entries


def darwin_copyfile_all(source_fd, destination_fd):
    if darwin_library().fcopyfile(source_fd, destination_fd, None, COPYFILE_ALL) != 0:
        raise darwin_error("fcopyfile(COPYFILE_ALL)")


def transfer_payload(source, output):
    if sys.platform == "darwin":
        darwin_copyfile_all(source.fileno(), output.fileno())
    else:
        shutil.copyfileobj(source, output, length=1024 * 1024)


def stage(row, source_fd, output, *, allow_atime_updates=False):
    source = path_parts(row["source"])
    expected = row["source_state"]
    with regular(source_fd, source, allow_atime_updates=allow_atime_updates) as (stream, info):
        if file_id(info) != expected["identity"]:
            raise CopyError(f"Source changed: {row['source']!r}")
        fd = output.fileno()
        if sys.platform == "darwin" and getattr(info, "st_flags", 0):
            raise CopyError(f"macOS file flags need separate handling before copying: {row['source']!r}")
        transfer_payload(stream, output)
        output.flush()
        verify_native(stream.fileno(), expected, row["source"])
        if file_id(os.fstat(stream.fileno())) != expected["identity"]:
            raise CopyError(f"Source changed during copy: {row['source']!r}")
        source_metadata = expected["metadata"]
        mode = source_metadata["mode"] & 0o777
        if sys.platform != "darwin":
            os.fchmod(fd, mode)
        os.utime(fd, ns=(info.st_atime_ns, info.st_mtime_ns))
        staged = os.fstat(fd)
        staged_metadata = stat_metadata(staged)
        if staged.st_size != info.st_size:
            raise CopyError(f"Staged size mismatch: {row['destination']!r}")
        required = {"mode": mode, "mtime_ns": source_metadata["mtime_ns"]}
        if sys.platform == "darwin":
            required.update({key: source_metadata[key] for key in ("mode", "uid", "gid", "flags", "native")})
            staged_metadata["native"] = darwin_metadata(fd)
        mismatches = [key for key, value in required.items() if staged_metadata[key] != value]
        if mismatches:
            raise CopyError(f"Destination could not preserve {', '.join(mismatches)}: {row['destination']!r}")
        os.fsync(fd)
        return file_id(staged), {
            "verified_fields": ["sha256", "size", *required],
            "source_birthtime": source_metadata["birthtime"],
            "destination_birthtime": staged_metadata["birthtime"],
            "birthtime_observation": "provenance only; creation-time preservation is not guaranteed",
        }


def set_publication_guard(fd):
    original_mode = stat.S_IMODE(os.fstat(fd).st_mode)
    original_acl = None
    if sys.platform == "darwin":
        original_acl = darwin_acl_text(darwin_library(), fd)
        darwin_set_acl(fd, darwin_write_guard_acl(original_acl))
    guarded_mode = original_mode & ~0o222
    try:
        if guarded_mode != original_mode:
            os.fchmod(fd, guarded_mode)
        os.fsync(fd)
        if stat.S_IMODE(os.fstat(fd).st_mode) != guarded_mode:
            raise CopyError("Could not make staged file read-only")
    except BaseException:
        if sys.platform == "darwin":
            darwin_set_acl(fd, original_acl)
        os.fchmod(fd, original_mode)
        raise
    return original_mode, original_acl


def restore_publication_guard(fd, guard):
    original_mode, original_acl = guard
    os.fchmod(fd, original_mode)
    if sys.platform == "darwin":
        darwin_set_acl(fd, original_acl)
    os.fsync(fd)


def execute_copy(row, roots, fds, journal, *, allow_atime_updates=False):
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
                staged_state, copied_metadata = stage(
                    row, source_fd, output, allow_atime_updates=allow_atime_updates,
                )
                if sha256_fd(fd) != row["source_state"]["sha256"]:
                    raise CopyError(f"Staged checksum mismatch: {row['destination']!r}")
                verify_path(source_fd, path_parts(row["source"]), row["source_state"],
                            allow_atime_updates=allow_atime_updates)
                check_roots(roots, fds)
                if file_id(os.fstat(fd)) != staged_state:
                    raise CopyError(f"Staged file changed before publication: {row['destination']!r}")
                guard = set_publication_guard(fd)
                original_mode, _ = guard
                guarded_mode = original_mode & ~0o222
                guarded_state = file_id(os.fstat(fd))
                if sha256_fd(fd) != row["source_state"]["sha256"]:
                    raise CopyError(f"Staged checksum mismatch under publication guard: {row['destination']!r}")
                if file_id(os.fstat(fd)) != guarded_state:
                    raise CopyError(f"Staged file changed under publication guard: {row['destination']!r}")
                verify_path(source_fd, path_parts(row["source"]), row["source_state"],
                            allow_atime_updates=allow_atime_updates)
                check_roots(roots, fds)
                with directory(dest_fd, destination[:-1]) as current:
                    if directory_id(os.fstat(current)) != directory_id(os.fstat(parent)):
                        raise CopyError(f"Destination parent changed: {row['destination']!r}")
                    current_state = file_id(os.stat(temporary, dir_fd=current, follow_symlinks=False))
                    if file_id(os.fstat(fd)) != guarded_state or current_state != guarded_state:
                        raise CopyError(f"Staged file changed before publication: {row['destination']!r}")
                    published = False
                    verified = False
                    try:
                        os.link(temporary, destination[-1], src_dir_fd=current, dst_dir_fd=current,
                                follow_symlinks=False)
                        published = True
                        verify_published_payload(fd, current, destination[-1],
                                                 row["source_state"]["sha256"], row["destination"])
                        os.unlink(temporary, dir_fd=current)
                        os.fsync(current)
                        restore_publication_guard(fd, guard)
                        guard = None
                        verify_published_payload(fd, current, destination[-1],
                                                 row["source_state"]["sha256"], row["destination"])
                        verify_published_metadata(fd, current, destination[-1],
                                                  row["source_state"], row["destination"])
                        os.fsync(current)
                        verified = True
                    except BaseException:
                        if published and not verified:
                            try:
                                if guard is not None:
                                    restore_publication_guard(fd, guard)
                                    guard = None
                            finally:
                                remove_published_if_same(current, destination[-1], staged_id,
                                                         row["destination"])
                        elif not published and guard is not None:
                            restore_publication_guard(fd, guard)
                        raise
        finally:
            try:
                info = os.stat(temporary, dir_fd=parent, follow_symlinks=False)
                if directory_id(info) == staged_id:
                    os.unlink(temporary, dir_fd=parent)
            except FileNotFoundError:
                pass
            os.fsync(parent)
    durable_record(journal, "verified", row, copied_metadata=copied_metadata)


def review_dispositions(rows, partials, args):
    metadata = {row["destination"]: row for row in rows
                if row["action"] == "already-present" and row["metadata_differences"]}
    partial_paths = {partial["path"] for partial in partials}
    accepted_keepers = set(args.accept_keeper_metadata)
    retained_partials = set(args.retain_partial)
    if accepted_keepers - metadata.keys():
        raise CopyError(f"No same-byte keeper metadata difference for: {sorted(accepted_keepers - metadata.keys())!r}")
    if retained_partials - partial_paths:
        raise CopyError(f"No scanned partial to retain for: {sorted(retained_partials - partial_paths)!r}")
    for path, row in metadata.items():
        row["keeper_metadata_disposition"] = "accept-destination" if path in accepted_keepers else "review-required"
    return {
        "unresolved_keeper_metadata": sorted(metadata.keys() - accepted_keepers),
        "retained_partials": sorted(retained_partials),
        "unresolved_partials": sorted(partial_paths - retained_partials),
    }


def run(args):
    allow_atime_updates = getattr(args, "allow_atime_updates", False)
    roots = tuple(path.resolve(strict=True) for path in (args.source, args.destination))
    if roots[0].is_relative_to(roots[1]) or roots[1].is_relative_to(roots[0]):
        raise CopyError("Source and destination roots must not overlap.")
    if args.apply:
        journal_path = args.journal.resolve()
        if any(journal_path.is_relative_to(root) for root in roots):
            raise CopyError("Keep the journal outside both data roots.")
    routes_path = args.routes.resolve(strict=True)
    if any(routes_path.is_relative_to(root) for root in roots):
        raise CopyError("Keep the route manifest outside both data roots.")
    routes = read_routes(routes_path)
    with directory_context(roots[0]) as source_fd, directory_context(roots[1]) as dest_fd:
        fds = source_fd, dest_fd
        check_roots(roots, fds)

        def inspect_route(route):
            return inspect(route, *fds, allow_atime_updates=allow_atime_updates)

        if args.workers == 1:
            rows = list(map(inspect_route, routes))
        else:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                rows = list(pool.map(inspect_route, routes))
        check_roots(roots, fds)
        partials = stale_partials(routes, dest_fd, allow_atime_updates=allow_atime_updates)
        dispositions = review_dispositions(rows, partials, args)
        plan = {"roots": [str(path) for path in roots],
                "root_identities": [directory_id(os.fstat(fd)) for fd in fds],
                "reserve_bytes": args.reserve_bytes, "files": rows,
                "stale_partials": partials, **dispositions,
                "stale_partial_scan_scope": "parent directories of destination paths in this plan only",
                "allow_atime_updates": allow_atime_updates,
                "read_access": ("file and directory reads may update access times where suppression is unavailable"
                                if allow_atime_updates else
                                "file and directory access-time updates must be suppressed"),
                "metadata_scope": ("Darwin mode, ownership, timestamps, flags, ACL and visible xattr fingerprints"
                                   if sys.platform == "darwin" else
                                   "basic stat fields; Linux ACLs and xattrs are not copied or compared")}
        token = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
        capacity, charges = budget(rows, dest_fd, args.reserve_bytes)
        collisions = sum(row["action"] == "collision" for row in rows)
        print(json.dumps({**plan, "fingerprint": token, "capacity": capacity,
                          "collisions": collisions}, indent=2), flush=True)
        if not args.apply:
            return 0
        if token != args.expect:
            raise CopyError("Plan changed or fingerprint did not match. Review a fresh dry run.")
        if any(row["blockers"] for row in rows):
            raise CopyError("Plan contains unsupported metadata. Review blockers in the dry run.")
        if collisions or not capacity["fits"]:
            raise CopyError("Plan has a destination collision or exceeds available space or inodes.")
        if dispositions["unresolved_partials"]:
            raise CopyError("Unreviewed partials remain. Review each partial before retrying.")
        if dispositions["unresolved_keeper_metadata"]:
            raise CopyError("Keeper metadata differs. Review the route plan before accepting the destination.")
        pending = [row for row in rows if row["action"] == "copy"]
        remaining_bytes = capacity["estimated_additional_bytes"]
        remaining_entries = capacity["planned_new_entries"]
        with journal_path.open("x", encoding="utf-8") as journal:
            os.fchmod(journal.fileno(), 0o600)
            durable_record(journal, "plan", {"fingerprint": token, "roots": plan["roots"],
                                             "root_identities": plan["root_identities"]},
                           stale_partials=partials, retained_partials=dispositions["retained_partials"])
            with directory_context(journal_path.parent) as directory_fd:
                os.fsync(directory_fd)
            for row, (charged_bytes, charged_entries) in zip(pending, charges):
                check_roots(roots, fds)
                _, free, free_inodes = available_space(dest_fd)
                if (free < remaining_bytes + args.reserve_bytes
                        or (free_inodes is not None and free_inodes < remaining_entries)):
                    raise CopyError("Destination space or inode budget changed. Review the remaining batch.")
                execute_copy(row, roots, fds, journal, allow_atime_updates=allow_atime_updates)
                remaining_bytes -= charged_bytes
                remaining_entries -= charged_entries
            for row in rows:
                if row["action"] == "already-present":
                    check_roots(roots, fds)
                    verify_path(source_fd, path_parts(row["source"]), row["source_state"],
                                allow_atime_updates=allow_atime_updates)
                    verify_path(dest_fd, path_parts(row["destination"]), row["destination_state"],
                                allow_atime_updates=allow_atime_updates)
                    durable_record(journal, "already-present", row)
            check_roots(roots, fds)
            if stale_partials(routes, dest_fd, allow_atime_updates=allow_atime_updates) != partials:
                raise CopyError("Partial inventory changed during apply. Review it before recording completion.")
            durable_record(journal, "complete", {"copied": len(pending),
                                                 "already_present": len(rows) - len(pending),
                                                 "retained_partials": len(dispositions["retained_partials"])})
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
    parser.add_argument("--allow-atime-updates", action="store_true",
                        help="Allow file or directory access-time updates where they cannot be suppressed")
    parser.add_argument("--accept-keeper-metadata", action="append", default=[], metavar="DESTINATION",
                        help="Accept reviewed metadata differences at this same-byte destination")
    parser.add_argument("--retain-partial", action="append", default=[], metavar="DESTINATION",
                        help="Record a reviewed decision to retain this relative partial path")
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
