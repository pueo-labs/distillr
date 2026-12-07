"""Tests for bound filesystem operations used by host workers."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from distill.llm.providers import _agent_directories as directories
from distill.llm.providers import _agent_files as files


def _root(tmp_path: Path) -> tuple[Path, tuple[int, int]]:
    root = tmp_path / "tasks"
    root.mkdir()
    validated = files.validated_task_root(root)
    assert validated is not None
    return validated


def test_create_and_remove_bound_task_directory(tmp_path: Path) -> None:
    root, identity = _root(tmp_path)
    child, child_identity = directories.create_task_directory(root, identity, "workspace")
    assert child == root / "workspace"
    assert child.is_dir()

    with pytest.raises(FileExistsError):
        directories.create_task_directory(root, identity, "workspace")
    assert not directories.remove_task_directory(
        child,
        root,
        identity,
        (child_identity[0], child_identity[1] + 1),
    )
    (child / "result.md").write_text("busy", encoding="utf-8")
    assert not directories.remove_task_directory(child, root, identity, child_identity)
    (child / "result.md").unlink()
    assert directories.remove_task_directory(child, root, identity, child_identity)
    assert not child.exists()


@pytest.mark.parametrize("name", ["", ".", "..", "../escape", "nested/path"])
def test_create_task_directory_rejects_unsafe_child_names(tmp_path: Path, name: str) -> None:
    root, identity = _root(tmp_path)
    with pytest.raises(OSError, match="safe direct child"):
        directories.create_task_directory(root, identity, name)


def test_remove_task_file_requires_exact_unchanged_content(tmp_path: Path) -> None:
    root, identity = _root(tmp_path)
    path = root / "claim"
    files.write_task_bytes(path, root, identity, b"claim receipt")
    assert not files.remove_task_file(
        path,
        root,
        identity,
        expected_content=b"wrong",
    )
    assert path.exists()
    assert not files.remove_task_file(
        tmp_path / "outside",
        root,
        identity,
        expected_content=b"claim receipt",
    )
    assert files.remove_task_file(
        path,
        root,
        identity,
        expected_content=b"claim receipt",
    )
    assert not path.exists()


def test_bound_removals_reject_replaced_root(tmp_path: Path) -> None:
    root, identity = _root(tmp_path)
    path = root / "claim"
    files.write_task_bytes(path, root, identity, b"receipt")
    old_root = tmp_path / "old-tasks"
    root.rename(old_root)
    root.mkdir()

    assert not files.remove_task_file(
        root / "claim",
        root,
        identity,
        expected_content=b"receipt",
    )
    old_validated = files.validated_task_root(old_root)
    assert old_validated is not None
    child, child_identity = directories.create_task_directory(
        old_validated[0], old_validated[1], "workspace"
    )
    assert not directories.remove_task_directory(
        child,
        root,
        identity,
        child_identity,
    )


def test_workspace_creation_rolls_back_on_post_create_root_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    checks = iter([True, False, True])
    monkeypatch.setattr(directories, "_open_bound_directory", lambda *_args: -1)
    monkeypatch.setattr(
        directories,
        "task_root_is_unchanged",
        lambda *_args: next(checks),
    )

    with pytest.raises(OSError, match="changed during directory creation"):
        directories.create_task_directory(root, identity, "workspace")
    assert not (root / "workspace").exists()


def test_workspace_creation_rolls_back_unvalidated_child(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    monkeypatch.setattr(directories, "_open_bound_directory", lambda *_args: -1)
    monkeypatch.setattr(directories, "task_root_is_unchanged", lambda *_args: True)
    monkeypatch.setattr(directories, "validated_task_root", lambda *_args: None)

    with pytest.raises(OSError, match="safe direct child"):
        directories.create_task_directory(root, identity, "workspace")
    assert not (root / "workspace").exists()


def test_directory_helpers_cover_bound_descriptor_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    calls: list[tuple[str, int]] = []

    def fake_mkdir(name: str, _mode: int, *, dir_fd: int) -> None:
        calls.append((name, dir_fd))

    monkeypatch.setattr(directories.os, "mkdir", fake_mkdir)
    monkeypatch.setattr(directories.os, "supports_dir_fd", {fake_mkdir})
    directories._mkdir_bound_child(root, identity, root / "child", "child", 7)
    assert calls == [("child", 7)]

    def fake_rmdir(name: str, *, dir_fd: int) -> None:
        calls.append((name, dir_fd))

    monkeypatch.setattr(directories.os, "rmdir", fake_rmdir)
    monkeypatch.setattr(directories.os, "supports_dir_fd", {fake_rmdir})
    monkeypatch.setattr(directories, "_open_bound_directory", lambda *_args: 9)
    monkeypatch.setattr(directories, "_close_task_descriptors", lambda *_args: None)
    monkeypatch.setattr(directories, "task_root_is_unchanged", lambda *_args: True)
    monkeypatch.setattr(
        directories,
        "validated_task_root",
        lambda path: (path, (3, 4)),
    )
    assert directories.remove_task_directory(root / "child", root, identity, (3, 4))
    assert calls[-1] == ("child", 9)


def test_directory_helpers_fail_closed_on_fallback_races(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    monkeypatch.setattr(directories, "task_root_is_unchanged", lambda *_args: False)
    with pytest.raises(OSError, match="changed before directory creation"):
        directories._mkdir_bound_child(root, identity, root / "child", "child", -1)

    monkeypatch.setattr(directories, "task_root_is_unchanged", lambda *_args: True)
    directories._remove_bound_child_directory(
        root,
        identity,
        root / "missing",
        "missing",
        -1,
    )

    child = root / "child"
    child.mkdir()
    validated_child = files.validated_task_root(child)
    assert validated_child is not None
    checks = iter([True, False])
    monkeypatch.setattr(
        directories,
        "task_root_is_unchanged",
        lambda *_args: next(checks),
    )
    monkeypatch.setattr(directories, "_open_bound_directory", lambda *_args: -1)
    assert not directories.remove_task_directory(
        child,
        root,
        identity,
        validated_child[1],
    )


class _OsProxy:
    """Delegate os lookups while isolating targeted overrides to _agent_files."""

    def __init__(self, **overrides: object) -> None:
        self._overrides = overrides

    def __getattr__(self, name: str) -> object:
        if name in self._overrides:
            return self._overrides[name]
        return getattr(os, name)


def test_validated_task_root_rejects_non_directory_and_path_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    regular = tmp_path / "not-a-dir"
    regular.write_text("file", encoding="utf-8")
    assert files.validated_task_root(regular) is None

    root = tmp_path / "tasks"
    root.mkdir()
    monkeypatch.setattr(files, "_same_path", lambda *_args: False)
    assert files.validated_task_root(root) is None


def test_open_task_file_covers_dir_fd_and_post_open_race_checks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    path = root / "task.json"
    path.write_bytes(b"hello")
    file_stat = path.lstat()
    dir_stat = root.lstat()

    closed: list[int] = []
    open_calls: list[tuple[object, int | None]] = []

    def fake_open_mismatch(target: object, _flags: int, *, dir_fd: int | None = None) -> int:
        open_calls.append((target, dir_fd))
        return 101

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            open=fake_open_mismatch,
            fstat=lambda _fd: SimpleNamespace(st_dev=identity[0], st_ino=identity[1] + 1),
            close=closed.append,
            supports_dir_fd={fake_open_mismatch},
        ),
    )
    assert files._open_task_file(path, root, identity, max_bytes=16) is None
    assert closed == [101]

    closed.clear()
    open_calls.clear()

    def fake_open_match(target: object, _flags: int, *, dir_fd: int | None = None) -> int:
        open_calls.append((target, dir_fd))
        return 101 if dir_fd is None else 102

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            open=fake_open_match,
            fstat=lambda fd: dir_stat if fd == 101 else file_stat,
            close=closed.append,
            supports_dir_fd={fake_open_match},
        ),
    )
    opened = files._open_task_file(path, root, identity, max_bytes=16)
    assert opened is not None
    assert opened[0] == 102
    assert opened[1] == 101
    assert open_calls[-1] == ("task.json", 101)
    assert closed == []

    monkeypatch.undo()
    checks = iter([True, False])
    monkeypatch.setattr(files, "task_root_is_unchanged", lambda *_args: next(checks))
    monkeypatch.setattr(files, "os", _OsProxy(supports_dir_fd=set()))
    assert files._open_task_file(path, root, identity, max_bytes=16) is None


def test_read_task_text_validates_bounds_root_utf8_and_post_read_stability(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    path = root / "task.json"
    path.write_bytes(b"hello")

    assert files.read_task_text(path, root, max_bytes=-1) is None
    assert files.read_task_text(path, tmp_path / "missing", max_bytes=16) is None
    assert files.read_task_text(path, root, max_bytes=16) == "hello"
    assert (
        files.read_task_text(
            path,
            root,
            max_bytes=16,
            root_identity=(identity[0], identity[1] + 1),
        )
        is None
    )

    bad_utf8 = root / "binary.json"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    assert files.read_task_text(bad_utf8, root, max_bytes=16, root_identity=identity) is None

    checks = iter([True, True, True, False])
    monkeypatch.setattr(files, "task_root_is_unchanged", lambda *_args: next(checks))
    assert files.read_task_text(path, root, max_bytes=16, root_identity=identity) is None


def test_unlink_bound_child_and_open_bound_directory_cover_dir_fd_and_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    unlinked: list[tuple[str, int]] = []

    def fake_unlink(name: str, *, dir_fd: int) -> None:
        unlinked.append((name, dir_fd))

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(unlink=fake_unlink, supports_dir_fd={fake_unlink}),
    )
    assert files._unlink_bound_child(root, identity, "child.tmp", 7) is True
    assert unlinked == [("child.tmp", 7)]

    def failing_unlink(_name: str, *, dir_fd: int) -> None:
        del dir_fd
        raise OSError("unlink denied")

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(unlink=failing_unlink, supports_dir_fd={failing_unlink}),
    )
    assert files._unlink_bound_child(root, identity, "child.tmp", 7) is False

    monkeypatch.undo()
    assert files._unlink_bound_child(root, (identity[0], identity[1] + 1), "child.tmp", -1) is False

    with pytest.raises(OSError, match="root changed before task creation"):
        files._open_bound_directory(root, (identity[0], identity[1] + 1))

    monkeypatch.setattr(files, "_OPEN_SUPPORTS_DIR_FD", False)
    assert files._open_bound_directory(root, identity) == -1

    dir_stat = root.lstat()
    closed: list[int] = []
    monkeypatch.setattr(files, "_OPEN_SUPPORTS_DIR_FD", True)
    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            open=lambda _path, _flags: 88,
            fstat=lambda _fd: dir_stat,
            close=closed.append,
        ),
    )
    assert files._open_bound_directory(root, identity) == 88
    assert closed == []

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            open=lambda _path, _flags: 89,
            fstat=lambda _fd: SimpleNamespace(st_dev=identity[0], st_ino=identity[1] + 1),
            close=closed.append,
        ),
    )
    with pytest.raises(OSError, match="root changed before task creation"):
        files._open_bound_directory(root, identity)
    assert closed == [89]


def test_remove_task_file_handles_same_size_mismatch_overread_drift_and_oserror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    path = root / "claim"
    files.write_task_bytes(path, root, identity, b"claim receipt")

    assert not files.remove_task_file(
        path,
        root,
        identity,
        expected_content=b"wrong receipt",
    )
    assert path.exists()

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(read=lambda _fd, size: b"x" * size),
    )
    assert not files.remove_task_file(
        path,
        root,
        identity,
        expected_content=b"claim receipt",
    )
    assert path.exists()

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(read=lambda _fd, _size: (_ for _ in ()).throw(OSError("read failed"))),
    )
    assert not files.remove_task_file(
        path,
        root,
        identity,
        expected_content=b"claim receipt",
    )
    assert path.exists()

    monkeypatch.undo()
    checks = iter([True, True, False])
    monkeypatch.setattr(files, "task_root_is_unchanged", lambda *_args: next(checks))
    assert not files.remove_task_file(
        path,
        root,
        identity,
        expected_content=b"claim receipt",
    )
    assert path.exists()


def test_open_temporary_task_covers_dir_fd_missing_lstat_drift_and_permissions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    temp_path = root / ".item.tmp"
    temp_path.write_bytes(b"")
    temp_stat = temp_path.lstat()

    open_calls: list[tuple[str, int | None]] = []

    def fake_open_dir_fd(
        name: str,
        _flags: int,
        _mode: int,
        *,
        dir_fd: int | None = None,
    ) -> int:
        open_calls.append((name, dir_fd))
        return 77

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            name="nt",
            open=fake_open_dir_fd,
            fstat=lambda _fd: temp_stat,
            close=lambda _fd: None,
        ),
    )
    fd, revision = files._open_temporary_task(temp_path, root, identity, 7)
    assert fd == 77
    assert revision == files._task_file_revision(temp_stat)
    assert open_calls == [(".item.tmp", 7)]

    missing_temp = root / ".vanished.tmp"
    closed: list[int] = []
    unlinked: list[str] = []
    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            open=lambda _path, _flags, _mode: 78,
            fstat=lambda _fd: temp_stat,
            close=closed.append,
        ),
    )
    monkeypatch.setattr(
        files,
        "_unlink_bound_child",
        lambda _root, _id, name, _dfd: unlinked.append(name) or True,
    )
    with pytest.raises(OSError, match="root changed during task creation"):
        files._open_temporary_task(missing_temp, root, identity, -1)
    assert closed == [78]
    assert unlinked == [".vanished.tmp"]

    closed.clear()
    unlinked.clear()
    monkeypatch.setattr(files, "task_root_is_unchanged", lambda *_args: False)
    with pytest.raises(OSError, match="root changed during task creation"):
        files._open_temporary_task(temp_path, root, identity, -1)
    assert closed == [78]
    assert unlinked == [".item.tmp"]

    monkeypatch.undo()
    closed.clear()
    unlinked.clear()
    world_readable = SimpleNamespace(
        st_mode=stat.S_IFREG | 0o644,
        st_dev=1,
        st_ino=2,
        st_nlink=1,
        st_size=0,
        st_mtime_ns=1234,
    )
    real_lstat = Path.lstat

    def fake_lstat(candidate: Path) -> object:
        if candidate == temp_path:
            return world_readable
        return real_lstat(candidate)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            name="posix",
            open=lambda _path, _flags, _mode: 79,
            fstat=lambda _fd: world_readable,
            close=closed.append,
        ),
    )
    monkeypatch.setattr(
        files,
        "_unlink_bound_child",
        lambda _root, _id, name, _dfd: unlinked.append(name) or True,
    )
    with pytest.raises(OSError, match="not owner-only"):
        files._open_temporary_task(temp_path, root, identity, -1)
    assert closed == [79]
    assert unlinked == [".item.tmp"]


def test_write_task_content_rejects_zero_progress_and_short_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(files, "os", _OsProxy(write=lambda _fd, _buf: 0))
    with pytest.raises(OSError, match="made no progress"):
        files._write_task_content(5, b"data")

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            write=lambda _fd, buf: len(buf),
            fsync=lambda _fd: None,
            fstat=lambda _fd: SimpleNamespace(st_size=2),
        ),
    )
    with pytest.raises(OSError, match="write was incomplete"):
        files._write_task_content(5, b"hello")


def test_publish_task_and_write_task_bytes_cover_dir_fd_and_rollback_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, identity = _root(tmp_path)
    with pytest.raises(OSError, match="not a direct child"):
        files.write_task_bytes(tmp_path / "outside.json", root, identity, b"x")

    target = root / "published.json"
    target.write_bytes(b"ok")
    written_revision = files._task_file_revision(target.lstat())
    temp_path = root / ".published.tmp"

    link_calls: list[tuple[str, str, int, int, bool]] = []
    fsynced: list[int] = []
    closed: list[int] = []
    unlinked: list[tuple[str, int]] = []

    def fake_link(
        src: str,
        dst: str,
        *,
        src_dir_fd: int,
        dst_dir_fd: int,
        follow_symlinks: bool,
    ) -> None:
        link_calls.append((src, dst, src_dir_fd, dst_dir_fd, follow_symlinks))

    def fake_unlink(name: str, *, dir_fd: int) -> None:
        unlinked.append((name, dir_fd))

    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            name="posix",
            link=fake_link,
            unlink=fake_unlink,
            close=closed.append,
            fsync=fsynced.append,
            supports_dir_fd={fake_link, fake_unlink},
        ),
    )
    files._publish_task(temp_path, target, root, identity, 9, 10, written_revision)
    assert link_calls == [(".published.tmp", "published.json", 9, 9, False)]
    assert unlinked == [(".published.tmp", 9)]
    assert closed == [10]
    assert fsynced == [9]

    monkeypatch.undo()
    monkeypatch.setattr(files, "task_root_is_unchanged", lambda *_args: False)
    monkeypatch.setattr(files, "os", _OsProxy(close=lambda _fd: None, supports_dir_fd=set()))
    with pytest.raises(OSError, match="root changed before task publication"):
        files._publish_task(temp_path, target, root, identity, -1, 11, written_revision)

    monkeypatch.undo()
    rolled_back: list[str] = []
    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            name="posix",
            link=lambda _src, _dst, *, follow_symlinks: None,
            close=lambda _fd: None,
            supports_dir_fd=set(),
        ),
    )
    monkeypatch.setattr(
        files,
        "_unlink_bound_child",
        lambda _root, _id, name, _dfd: rolled_back.append(name) or False,
    )
    with pytest.raises(OSError, match="temporary file could not be removed"):
        files._publish_task(temp_path, target, root, identity, -1, 12, written_revision)
    assert rolled_back == [".published.tmp", "published.json", ".published.tmp"]

    rolled_back.clear()
    monkeypatch.setattr(
        files,
        "os",
        _OsProxy(
            name="nt",
            O_TEMPORARY=0x40,
            link=lambda _src, _dst, *, follow_symlinks: None,
            close=lambda _fd: None,
            supports_dir_fd=set(),
        ),
    )
    wrong_revision = (
        written_revision[0],
        written_revision[1],
        written_revision[2],
        written_revision[3] + 1,
        written_revision[4],
    )
    with pytest.raises(OSError, match="root changed during task publication"):
        files._publish_task(temp_path, target, root, identity, -1, 13, wrong_revision)
    assert rolled_back == ["published.json", ".published.tmp"]

    monkeypatch.undo()
    monkeypatch.setattr(files, "_write_task_content", lambda _fd, _data: (0, 999_999, 1, 1, 0))
    with pytest.raises(OSError, match="file changed during write"):
        files.write_task_bytes(root / "changed.json", root, identity, b"x")
