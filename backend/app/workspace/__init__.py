"""持久化 UserWorkspace 与 Project Workdir 文件边界。"""

from .filesystem import Workspace


def __getattr__(name: str):
    if name == "Workdir":
        from .workdir import Workdir

        return Workdir
    raise AttributeError(name)

__all__ = ["Workspace", "Workdir"]
