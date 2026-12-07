"""Direct boundary tests for race-aware confined filesystem reads."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Never, cast

import pytest

from distill.library import confined


def _stat_with_inode(file_stat: os.stat_result, inode: int) -> os.stat_result:
    values = list(file_stat)
    values[1] = inode
    return os.stat_result(values)


def test_stability_compares_ctime_only_between_path_stats(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "source.txt"
    source.write_text("stable", encoding="utf-8")
    initial = source.lstat()
    descriptor = cast(
        os.stat_result,
        SimpleNamespace(
            st_dev=initial.st_dev,
            st_ino=initial.st_ino,
            st_nlink=initial.st_nlink,
            st_size=initial.st_size,
            st_mtime_ns=initial.st_mtime_ns,
            st_ctime_ns=initial.st_ctime_ns + 1,
        ),
    )
    monkeypatch.setattr(
        confined,
        "validate_confined_path",
        lambda *_args, **_kwargs: (source, initial),
    )

    assert confined._descriptor_read_stayed_stable(source, root, initial, descriptor)

    changed_path = cast(
        os.stat_result,
        SimpleNamespace(
            st_dev=initial.st_dev,
            st_ino=initial.st_ino,
            st_nlink=initial.st_nlink,
            st_size=initial.st_size,
            st_mtime_ns=initial.st_mtime_ns,
            st_ctime_ns=initial.st_ctime_ns + 1,
        ),
    )
    monkeypatch.setattr(
        confined,
        "validate_confined_path",
        lambda *_args, **_kwargs: (source, changed_path),
    )
    assert not confined._descriptor_read_stayed_stable(source, root, initial, descriptor)


def test_candidate_rejects_missing_root_outside_path_and_root_itself(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    assert confined._candidate_under_root(missing / "note.md", missing) is None

    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    assert confined._candidate_under_root(outside, root) is None
    assert confined.validate_confined_path(outside, root, expect_directory=False) is None
    assert confined._candidate_under_root(root, root) is None


def test_link_like_detects_reparse_metadata_and_junctions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reparse_flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)) or 0x400
    reparse_stat = cast(
        os.stat_result,
        SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=reparse_flag),
    )
    monkeypatch.setattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", reparse_flag, raising=False)
    assert confined._is_link_like(tmp_path / "file", reparse_stat)

    ordinary_stat = cast(
        os.stat_result,
        SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0),
    )
    monkeypatch.setattr(Path, "is_junction", lambda _path: pytest.fail("redundant lookup"))
    assert not confined._is_link_like(tmp_path / "file", ordinary_stat)

    portable_stat = cast(os.stat_result, SimpleNamespace(st_mode=stat.S_IFDIR))
    monkeypatch.setattr(Path, "is_junction", lambda _path: True, raising=False)
    assert confined._is_link_like(tmp_path / "junction", portable_stat)


def test_validate_rejects_non_directory_root_intermediate_file_and_wrong_final_type(
    tmp_path: Path,
) -> None:
    root_file = tmp_path / "root-file"
    root_file.write_text("not a directory", encoding="utf-8")
    assert (
        confined.validate_confined_path(
            root_file / "child",
            root_file,
            expect_directory=False,
        )
        is None
    )

    root = tmp_path / "root"
    root.mkdir()
    intermediate = root / "intermediate"
    intermediate.write_text("file", encoding="utf-8")
    assert (
        confined.validate_confined_path(
            intermediate / "child.md",
            root,
            expect_directory=False,
        )
        is None
    )
    assert confined.validate_confined_path(intermediate, root, expect_directory=True) is None
    assert (
        confined.validate_confined_path(root / "missing.md", root, expect_directory=False) is None
    )


def test_read_rejects_open_errors_invalid_utf8_and_final_identity_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    note = root / "note.md"
    note.write_text("safe", encoding="utf-8")

    real_open = confined.os.open

    def fail_open(_path: Path, _flags: int) -> int:
        raise OSError("denied")

    monkeypatch.setattr(confined.os, "open", fail_open)
    assert confined.read_confined_text(note, root, max_bytes=100) is None
    monkeypatch.setattr(confined.os, "open", real_open)

    note.write_bytes(b"\xff")
    assert confined.read_confined_text(note, root, max_bytes=100) is None

    note.write_text("safe", encoding="utf-8")
    real_validate = confined.validate_confined_path
    calls = 0

    def changed_on_final(
        path: Path,
        trusted_root: Path,
        *,
        expect_directory: bool,
    ) -> tuple[Path, os.stat_result] | None:
        nonlocal calls
        calls += 1
        result = real_validate(path, trusted_root, expect_directory=expect_directory)
        if calls == 3 and result is not None:
            return result[0], _stat_with_inode(result[1], result[1].st_ino + 1)
        return result

    monkeypatch.setattr(confined, "validate_confined_path", changed_on_final)
    assert confined.read_confined_text(note, root, max_bytes=100) is None


def test_read_bytes_rejects_negative_limit(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    note = root / "note.md"
    note.write_text("safe", encoding="utf-8")

    assert confined.read_confined_bytes(note, root, max_bytes=-1) is None


def test_copy_confined_file_streams_a_stable_owner_only_snapshot(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "source.bin"
    source.write_bytes(b"stable input")
    destination = tmp_path / "snapshot.bin"

    assert confined.copy_confined_file(source, root, destination, max_bytes=64)
    assert destination.read_bytes() == b"stable input"
    if os.name != "nt":
        assert stat.S_IMODE(destination.stat().st_mode) == 0o600


def test_copy_confined_file_rejects_oversize_hardlink_and_existing_destination(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "source.bin"
    source.write_bytes(b"too large")
    destination = tmp_path / "snapshot.bin"

    assert not confined.copy_confined_file(source, root, destination, max_bytes=3)
    assert not destination.exists()

    hardlink = root / "hardlink.bin"
    os.link(source, hardlink)
    assert not confined.copy_confined_file(source, root, destination, max_bytes=64)
    assert not destination.exists()

    source.unlink()
    hardlink.unlink()
    source.write_bytes(b"normal")
    destination.write_bytes(b"preserve")
    assert not confined.copy_confined_file(source, root, destination, max_bytes=64)
    assert destination.read_bytes() == b"preserve"


def test_read_confined_text_prefix_limits_characters_and_rejects_unsafe_files(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "transcript.txt"
    source.write_text("alpha βeta gamma", encoding="utf-8")

    assert (
        confined.read_confined_text_prefix(
            source,
            root,
            max_file_bytes=128,
            max_chars=10,
        )
        == "alpha βeta"
    )
    assert (
        confined.read_confined_text_prefix(
            source,
            root,
            max_file_bytes=3,
            max_chars=10,
        )
        is None
    )

    invalid_tail = root / "invalid-tail.txt"
    invalid_tail.write_bytes(b"valid prefix\xff")
    assert (
        confined.read_confined_text_prefix(
            invalid_tail,
            root,
            max_file_bytes=128,
            max_chars=5,
        )
        is None
    )

    hardlink = root / "transcript-hardlink.txt"
    os.link(source, hardlink)
    assert (
        confined.read_confined_text_prefix(
            source,
            root,
            max_file_bytes=128,
            max_chars=10,
        )
        is None
    )


def test_read_confined_text_prefix_stops_when_open_file_grows_past_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "growing.txt"
    source.write_text("a", encoding="utf-8")
    requested: list[int] = []

    class GrowingStream:
        closed = False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.closed = True

        def read(self, size: int) -> bytes:
            requested.append(size)
            return b"x" * size

        def fileno(self) -> int:
            return 10

    stream = GrowingStream()
    monkeypatch.setattr(
        confined,
        "_open_confined_descriptor",
        lambda *_args, **_kwargs: (10, source, source.stat()),
    )
    monkeypatch.setattr(confined.os, "fdopen", lambda *_args, **_kwargs: stream)

    assert (
        confined.read_confined_text_prefix(
            source,
            root,
            max_file_bytes=5,
            max_chars=2,
        )
        is None
    )
    assert requested == [6]
    assert stream.closed


def test_read_closes_descriptor_when_descriptor_setup_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    note = root / "note.md"
    note.write_text("safe", encoding="utf-8")
    opened: set[int] = set()
    closed: list[int] = []
    real_open = confined.os.open
    real_fstat = confined.os.fstat
    real_close = confined.os.close

    def tracked_open(path: str | bytes | os.PathLike[str], flags: int, mode: int = 0o777) -> int:
        descriptor = real_open(path, flags, mode)
        opened.add(descriptor)
        return descriptor

    def failing_fstat(descriptor: int) -> os.stat_result:
        if descriptor in opened:
            raise OSError()
        return real_fstat(descriptor)

    def tracked_close(descriptor: int) -> None:
        if descriptor in opened:
            closed.append(descriptor)
        real_close(descriptor)

    monkeypatch.setattr(confined.os, "open", tracked_open)
    monkeypatch.setattr(confined.os, "fstat", failing_fstat)
    monkeypatch.setattr(confined.os, "close", tracked_close)

    assert confined.read_confined_text(note, root, max_bytes=100) is None
    assert len(closed) == 1


def test_scan_bounds_entries_files_suffixes_and_file_size(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("skip", encoding="utf-8")
    (root / "b.md").write_text("b", encoding="utf-8")
    (root / "c.md").write_text("cc", encoding="utf-8")

    assert (
        confined._scan_confined_files(
            root,
            root,
            suffix=".json",
            max_entries=10,
            max_files=10,
            max_file_bytes=10,
        )
        == []
    )
    assert (
        confined._scan_confined_files(
            root,
            root,
            suffix=".md",
            max_entries=1,
            max_files=10,
            max_file_bytes=10,
        )
        is None
    )
    assert (
        confined._scan_confined_files(
            root,
            root,
            suffix=".md",
            max_entries=10,
            max_files=0,
            max_file_bytes=10,
        )
        is None
    )
    assert (
        confined._scan_confined_files(
            root,
            root,
            suffix=".md",
            max_entries=10,
            max_files=10,
            max_file_bytes=1,
        )
        is None
    )


def test_list_handles_missing_and_unreadable_directories(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    missing = root / "missing"
    options = {
        "suffix": ".md",
        "max_entries": 10,
        "max_files": 10,
        "max_file_bytes": 100,
    }
    assert confined.list_confined_files(missing, root, **options) == []

    unreadable = root / "unreadable"
    unreadable.mkdir()
    real_lstat = Path.lstat

    def fail_target_lstat(path: Path) -> os.stat_result:
        if path == unreadable:
            raise OSError("denied")
        return real_lstat(path)

    monkeypatch.setattr(Path, "lstat", fail_target_lstat)
    assert confined.list_confined_files(unreadable, root, **options) is None


def test_list_rejects_scan_errors_limits_and_directory_identity_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    directory = root / "notes"
    directory.mkdir()
    options = {
        "suffix": ".md",
        "max_entries": 10,
        "max_files": 10,
        "max_file_bytes": 100,
    }

    def fail_scandir(_directory: Path) -> Never:
        raise OSError("denied")

    monkeypatch.setattr(confined.os, "scandir", fail_scandir)
    assert confined.list_confined_files(directory, root, **options) is None
    monkeypatch.undo()

    (directory / "a.md").write_text("a", encoding="utf-8")
    assert (
        confined.list_confined_files(
            directory,
            root,
            suffix=".md",
            max_entries=10,
            max_files=0,
            max_file_bytes=100,
        )
        is None
    )

    (directory / "a.md").unlink()
    real_validate = confined.validate_confined_path
    calls = 0

    def changed_directory(
        path: Path,
        trusted_root: Path,
        *,
        expect_directory: bool,
    ) -> tuple[Path, os.stat_result] | None:
        nonlocal calls
        result = real_validate(path, trusted_root, expect_directory=expect_directory)
        calls += 1
        if calls == 2 and result is not None:
            return result[0], _stat_with_inode(result[1], result[1].st_ino + 1)
        return result

    monkeypatch.setattr(confined, "validate_confined_path", changed_directory)
    assert confined.list_confined_files(directory, root, **options) is None


def test_list_confined_directories_sorts_and_enforces_both_limits(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    parent = root / "topics"
    parent.mkdir()
    (parent / "zeta").mkdir()
    (parent / "alpha").mkdir()
    (parent / "ordinary.txt").write_text("ignored", encoding="utf-8")

    assert confined.list_confined_directories(
        parent,
        root,
        max_entries=10,
        max_directories=10,
    ) == [parent / "alpha", parent / "zeta"]
    assert (
        confined.list_confined_directories(
            parent,
            root,
            max_entries=1,
            max_directories=10,
        )
        is None
    )
    assert (
        confined.list_confined_directories(
            parent,
            root,
            max_entries=10,
            max_directories=1,
        )
        is None
    )


def test_list_confined_directories_rejects_unreadable_and_wrong_type(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    directory = root / "topics"
    directory.mkdir()
    ordinary_file = root / "topics.txt"
    ordinary_file.write_text("not a directory", encoding="utf-8")
    real_lstat = Path.lstat

    def fail_target_lstat(path: Path) -> os.stat_result:
        if path == directory:
            raise OSError("denied")
        return real_lstat(path)

    monkeypatch.setattr(Path, "lstat", fail_target_lstat)
    assert (
        confined.list_confined_directories(
            directory,
            root,
            max_entries=10,
            max_directories=10,
        )
        is None
    )
    monkeypatch.undo()
    assert (
        confined.list_confined_directories(
            ordinary_file,
            root,
            max_entries=10,
            max_directories=10,
        )
        is None
    )


def test_list_confined_directories_rejects_scan_and_identity_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    directory = root / "topics"
    directory.mkdir()
    options = {"max_entries": 10, "max_directories": 10}

    def fail_scandir(_directory: Path) -> Never:
        raise OSError("denied")

    monkeypatch.setattr(confined.os, "scandir", fail_scandir)
    assert confined.list_confined_directories(directory, root, **options) is None
    monkeypatch.undo()

    monkeypatch.setattr(confined, "_scan_confined_directories", lambda *_args, **_kwargs: None)
    assert confined.list_confined_directories(directory, root, **options) is None
    monkeypatch.undo()

    real_validate = confined.validate_confined_path
    calls = 0

    def changed_directory(
        path: Path,
        trusted_root: Path,
        *,
        expect_directory: bool,
    ) -> tuple[Path, os.stat_result] | None:
        nonlocal calls
        result = real_validate(path, trusted_root, expect_directory=expect_directory)
        calls += 1
        if calls == 2 and result is not None:
            return result[0], _stat_with_inode(result[1], result[1].st_ino + 1)
        return result

    monkeypatch.setattr(confined, "validate_confined_path", changed_directory)
    assert confined.list_confined_directories(directory, root, **options) is None


def test_open_confined_descriptor_rejects_missing_and_post_open_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    assert confined.read_confined_bytes(root / "missing.md", root, max_bytes=100) is None

    note = root / "note.md"
    note.write_text("safe", encoding="utf-8")
    real_validate = confined.validate_confined_path
    calls = 0

    def vanish_after_open(
        path: Path,
        trusted_root: Path,
        *,
        expect_directory: bool,
    ) -> tuple[Path, os.stat_result] | None:
        nonlocal calls
        calls += 1
        if calls == 2:
            return None
        return real_validate(path, trusted_root, expect_directory=expect_directory)

    monkeypatch.setattr(confined, "validate_confined_path", vanish_after_open)
    assert confined.read_confined_bytes(note, root, max_bytes=100) is None


def test_read_confined_bytes_and_prefix_close_descriptor_when_fdopen_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    note = root / "note.md"
    note.write_text("safe", encoding="utf-8")
    closed: list[int] = []
    real_close = confined.os.close

    def tracked_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    def fail_fdopen(*_args: object, **_kwargs: object) -> object:
        raise OSError("fdopen failed")

    monkeypatch.setattr(confined.os, "fdopen", fail_fdopen)
    monkeypatch.setattr(confined.os, "close", tracked_close)

    assert confined.read_confined_bytes(note, root, max_bytes=100) is None
    assert confined.read_confined_text_prefix(note, root, max_file_bytes=100, max_chars=4) is None
    assert len(closed) == 2


def test_read_confined_text_prefix_boundary_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    short_file = root / "short.txt"
    short_file.write_text("hello", encoding="utf-8")

    assert (
        confined.read_confined_text_prefix(
            short_file,
            root,
            max_file_bytes=100,
            max_chars=-1,
        )
        is None
    )
    assert (
        confined.read_confined_text_prefix(
            short_file,
            root,
            max_file_bytes=100,
            max_chars=50,
        )
        == "hello"
    )

    large_file = root / "large.txt"
    large_file.write_text("a" * 9000, encoding="utf-8")
    assert (
        confined.read_confined_text_prefix(
            large_file,
            root,
            max_file_bytes=10_000,
            max_chars=5,
        )
        == "aaaaa"
    )

    monkeypatch.setattr(confined, "_descriptor_read_stayed_stable", lambda *_args: False)
    assert (
        confined.read_confined_text_prefix(
            short_file,
            root,
            max_file_bytes=100,
            max_chars=5,
        )
        is None
    )


def test_remove_file_with_identity_unlinks_only_matching_inode(tmp_path: Path) -> None:
    target = tmp_path / "temp.bin"
    target.write_bytes(b"one")
    other = tmp_path / "other.bin"
    other.write_bytes(b"two")
    other_stat = other.lstat()

    confined._remove_file_with_identity(target, (other_stat.st_dev, other_stat.st_ino))
    assert target.exists()

    target_stat = target.lstat()
    confined._remove_file_with_identity(target, (target_stat.st_dev, target_stat.st_ino))
    assert not target.exists()


def test_open_snapshot_destination_cleans_up_non_private_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "snapshot.bin"
    real_fstat = confined.os.fstat

    def multiplied_nlink(fd: int) -> os.stat_result:
        actual = real_fstat(fd)
        values = list(actual)
        values[3] = 2
        return os.stat_result(values)

    monkeypatch.setattr(confined.os, "fstat", multiplied_nlink)
    try:
        assert confined._open_snapshot_destination(destination) is None
    finally:
        monkeypatch.undo()
    assert not destination.exists()


def test_stream_snapshot_rejects_growth_and_short_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(b"abcdef")
    dst = tmp_path / "dst.bin"

    src_fd = os.open(src, os.O_RDONLY)
    dst_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    assert confined._stream_snapshot(src_fd, dst_fd, max_bytes=3) is None

    class ShortDestStream:
        closed = False

        def __enter__(self) -> ShortDestStream:
            return self

        def __exit__(self, *_args: object) -> None:
            self.closed = True

        def write(self, _chunk: bytes) -> int:
            return 1

        def flush(self) -> None:
            return None

        def close(self) -> None:
            self.closed = True

    real_fdopen = confined.os.fdopen
    src_fd = os.open(src, os.O_RDONLY)
    dst_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    short_dst = ShortDestStream()

    def short_write_fdopen(fd: int, mode: str) -> object:
        if mode == "wb":
            os.close(fd)
            return short_dst
        return real_fdopen(fd, mode)

    monkeypatch.setattr(confined.os, "fdopen", short_write_fdopen)
    assert confined._stream_snapshot(src_fd, dst_fd, max_bytes=10) is None
    assert short_dst.closed


def test_stream_snapshot_cleans_up_descriptors_and_streams_on_fdopen_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(b"abcdef")
    dst = tmp_path / "dst.bin"
    real_fdopen = confined.os.fdopen

    # First fdopen failure closes both raw descriptors
    src_fd = os.open(src, os.O_RDONLY)
    dst_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    monkeypatch.setattr(
        confined.os,
        "fdopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("first fdopen failed")),
    )
    assert confined._stream_snapshot(src_fd, dst_fd, max_bytes=10) is None

    # Second fdopen failure closes opened source stream and raw destination descriptor
    src_fd = os.open(src, os.O_RDONLY)
    dst_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)

    def fail_second_fdopen(fd: int, mode: str) -> object:
        if mode == "wb":
            raise OSError("second fdopen failed")
        return real_fdopen(fd, mode)

    monkeypatch.setattr(confined.os, "fdopen", fail_second_fdopen)
    assert confined._stream_snapshot(src_fd, dst_fd, max_bytes=10) is None

    # Failure in context entry closes both open streams in finally
    class BrokenEnterStream:
        def __init__(self, *, fail_enter: bool) -> None:
            self.closed = False
            self._fail_enter = fail_enter

        def __enter__(self) -> BrokenEnterStream:
            if self._fail_enter:
                raise OSError("enter failed")
            return self

        def __exit__(self, *_args: object) -> None:
            self.closed = True

        def close(self) -> None:
            self.closed = True

    src_stream = BrokenEnterStream(fail_enter=True)
    dst_stream = BrokenEnterStream(fail_enter=False)
    src_fd = os.open(src, os.O_RDONLY)
    dst_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)

    def broken_enter_fdopen(fd: int, mode: str) -> object:
        os.close(fd)
        return src_stream if mode == "rb" else dst_stream

    monkeypatch.setattr(confined.os, "fdopen", broken_enter_fdopen)
    assert confined._stream_snapshot(src_fd, dst_fd, max_bytes=10) is None
    assert src_stream.closed
    assert dst_stream.closed


def test_copy_confined_file_removes_destination_on_stream_or_stability_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "source.bin"
    source.write_bytes(b"payload")
    destination = tmp_path / "snapshot.bin"

    # Destination lstat failure reports unstable
    assert not confined._snapshot_destination_stayed_stable(
        tmp_path / "missing.bin",
        (0, 0),
        source.lstat(),
    )

    # Stream failure removes newly created destination
    real_stream = confined._stream_snapshot

    def fail_stream(
        source_descriptor: int,
        destination_descriptor: int,
        *,
        max_bytes: int,
    ) -> None:
        os.close(source_descriptor)
        os.close(destination_descriptor)

    monkeypatch.setattr(confined, "_stream_snapshot", fail_stream)
    assert not confined.copy_confined_file(source, root, destination, max_bytes=64)
    assert not destination.exists()

    # Post-copy stability failure removes destination
    monkeypatch.setattr(confined, "_stream_snapshot", real_stream)
    monkeypatch.setattr(confined, "_descriptor_read_stayed_stable", lambda *_args: False)
    assert not confined.copy_confined_file(source, root, destination, max_bytes=64)
    assert not destination.exists()


def test_list_confined_files_happy_path_and_invalid_directory(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    notes = root / "notes"
    notes.mkdir()
    (notes / "b.md").write_text("b", encoding="utf-8")
    (notes / "a.md").write_text("a", encoding="utf-8")
    (notes / "ignore.txt").write_text("x", encoding="utf-8")

    assert confined.list_confined_files(
        notes,
        root,
        suffix=".md",
        max_entries=10,
        max_files=10,
        max_file_bytes=100,
    ) == [notes / "a.md", notes / "b.md"]

    ordinary_file = root / "not_a_dir.md"
    ordinary_file.write_text("x", encoding="utf-8")
    assert (
        confined.list_confined_files(
            ordinary_file,
            root,
            suffix=".md",
            max_entries=10,
            max_files=10,
            max_file_bytes=100,
        )
        is None
    )


def test_list_confined_directories_handles_missing_entry_oserror_and_unsafe_child(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    assert (
        confined.list_confined_directories(
            root / "missing",
            root,
            max_entries=10,
            max_directories=10,
        )
        == []
    )

    parent = root / "topics"
    parent.mkdir()
    child = parent / "ai"
    child.mkdir()

    class BrokenDirEntry:
        name = "ai"

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            raise OSError("stat failed")

    class FakeScandir:
        def __enter__(self) -> list[BrokenDirEntry]:
            return [BrokenDirEntry()]

        def __exit__(self, *_args: object) -> None:
            return None

    monkeypatch.setattr(confined.os, "scandir", lambda _path: FakeScandir())
    assert (
        confined.list_confined_directories(
            parent,
            root,
            max_entries=10,
            max_directories=10,
        )
        is None
    )
    monkeypatch.undo()

    real_validate = confined.validate_confined_path

    def reject_child(
        path: Path,
        trusted_root: Path,
        *,
        expect_directory: bool,
    ) -> tuple[Path, os.stat_result] | None:
        if path == child:
            return None
        return real_validate(path, trusted_root, expect_directory=expect_directory)

    monkeypatch.setattr(confined, "validate_confined_path", reject_child)
    assert (
        confined.list_confined_directories(
            parent,
            root,
            max_entries=10,
            max_directories=10,
        )
        is None
    )
