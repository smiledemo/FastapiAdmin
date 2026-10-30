"""用户 Workspace 中 Memory 文件的安全读写边界。"""

from __future__ import annotations

import errno
import os
import stat
import uuid
from pathlib import PurePosixPath

from app.utils.paths import open_directory_fd, open_regular_file_fd
from app.workspace.paths import user_workspace_dir


class Workspace:
    def __init__(self, uid: str):
        self._root = user_workspace_dir(uid)

    @staticmethod
    def _parts(path: str) -> tuple[str, ...]:
        raw = str(path or "").strip()
        pure = PurePosixPath(raw)
        if not raw or not pure.is_absolute() or ".." in pure.parts or "\\" in raw:
            raise ValueError("invalid Workspace path")
        return tuple(pure.parts[1:])

    def read_authorized_file_prefix(self, path: str, max_bytes: int) -> tuple[bytes, bool]:
        if max_bytes < 0:
            raise ValueError("file read limit must be non-negative")
        with open_regular_file_fd(self._root, self._parts(path)) as (source_fd, _):
            content = bytearray()
            while len(content) <= max_bytes:
                chunk = os.read(source_fd, min(1024 * 1024, max_bytes + 1 - len(content)))
                if not chunk:
                    break
                content.extend(chunk)
        return bytes(content[:max_bytes]), len(content) > max_bytes

    def replace_authorized_file(self, path: str, content: bytes) -> dict:
        parts = self._parts(path)
        if not parts:
            raise IsADirectoryError(path)
        try:
            parent_fd = open_directory_fd(self._root, parts[:-1])
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise PermissionError("symlink paths are not allowed") from exc
            raise
        temp_name = f".memory-replace-{uuid.uuid4().hex}"
        temp_fd = None
        try:
            try:
                target_stat = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                target_stat = None
            if target_stat is not None and not stat.S_ISREG(target_stat.st_mode):
                raise PermissionError("only regular files can be replaced")

            temp_fd = os.open(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
            offset = 0
            while offset < len(content):
                offset += os.write(temp_fd, content[offset:])
            os.fsync(temp_fd)
            item_stat = os.fstat(temp_fd)
            os.close(temp_fd)
            temp_fd = None
            os.rename(temp_name, parts[-1], src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            os.fsync(parent_fd)
            return {"is_dir": False, "size": item_stat.st_size, "modified_at": item_stat.st_mtime}
        finally:
            if temp_fd is not None:
                os.close(temp_fd)
            try:
                os.unlink(temp_name, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
            os.close(parent_fd)
