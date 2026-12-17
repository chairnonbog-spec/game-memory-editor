"""进程列表的纯逻辑：窗口过滤后的分组、同名 exe 折叠与关键字过滤。

不依赖 Qt，方便单测；界面只负责把 ``ProcessGroup`` / ``ProcessRow`` 画成树。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..backend.base import ProcessInfo, WindowInfo, arch_label

NO_WINDOW_TITLE = "（无窗口）"


@dataclass(frozen=True)
class ProcessRow:
    """树里的一个叶子节点：一个窗口，或一个没有窗口的进程。"""

    pid: int
    name: str
    arch: str = "unknown"
    title: str = ""
    exe_path: str = ""
    hwnd: int = 0
    has_window: bool = True

    @property
    def arch_label(self) -> str:
        return arch_label(self.arch)

    @property
    def display_title(self) -> str:
        return self.title.strip() or NO_WINDOW_TITLE

    def matches(self, keyword: str) -> bool:
        if not keyword:
            return True
        return keyword in (self.title or "").lower() or keyword in self.name.lower() or keyword in self.exe_path.lower()


@dataclass
class ProcessGroup:
    """同一 exe 的多个进程 / 窗口折叠成一组。"""

    key: str
    name: str
    exe_path: str = ""
    rows: list[ProcessRow] = field(default_factory=list)

    @property
    def label(self) -> str:
        if len(self.rows) > 1:
            return f"{self.name}（{len(self.rows)}）"
        return self.name

    @property
    def matches(self) -> bool:
        return bool(self.rows)


def build_process_groups(
    windows: list[WindowInfo],
    processes: list[ProcessInfo],
    include_all: bool = False,
    keyword: str = "",
) -> list[ProcessGroup]:
    """把窗口 + 进程列表整理成「按 exe 分组」的结构。

    - ``windows`` 来自后端 ``list_windows()``，默认只含可见顶层窗口；
    - ``processes`` 仅在 ``include_all=True`` 时用于补充无窗口进程；
    - ``keyword`` 匹配窗口标题 / 进程名 / exe 路径；命中组名或路径时保留该组全部行。
    """
    keyword = (keyword or "").strip().lower()
    proc_by_pid = {item.pid: item for item in processes}
    groups: dict[str, ProcessGroup] = {}
    pids_with_window: set[int] = set()

    def ensure_group(key: str, name: str, exe: str) -> ProcessGroup:
        group = groups.get(key)
        if group is None:
            group = ProcessGroup(key=key, name=name, exe_path=exe)
            groups[key] = group
        return group

    for window in windows:
        proc = proc_by_pid.get(window.pid)
        name = window.process_name or (proc.name if proc else "") or f"PID {window.pid}"
        exe = window.exe_path or (proc.exe_path if proc else "")
        arch = window.arch if window.arch != "unknown" else (proc.arch if proc else "unknown")
        key = _group_key(exe, name, window.pid)
        group = ensure_group(key, name, exe)
        group.rows.append(
            ProcessRow(
                pid=window.pid,
                name=name,
                arch=arch,
                title=window.display_title,
                exe_path=exe,
                hwnd=window.hwnd,
                has_window=True,
            )
        )
        pids_with_window.add(window.pid)

    if include_all:
        for proc in processes:
            if proc.pid in pids_with_window:
                continue
            key = _group_key(proc.exe_path, proc.name, proc.pid)
            group = ensure_group(key, proc.name, proc.exe_path)
            group.rows.append(
                ProcessRow(
                    pid=proc.pid,
                    name=proc.name,
                    arch=proc.arch,
                    title=NO_WINDOW_TITLE,
                    exe_path=proc.exe_path,
                    hwnd=0,
                    has_window=False,
                )
            )

    result: list[ProcessGroup] = []
    for group in groups.values():
        group_matches = bool(keyword) and (keyword in group.name.lower() or keyword in group.exe_path.lower())
        visible_rows = list(group.rows) if group_matches else [row for row in group.rows if row.matches(keyword)]
        if not visible_rows:
            continue
        visible_rows.sort(key=lambda item: (not item.has_window, item.title.lower(), item.pid))
        group.rows = visible_rows
        result.append(group)

    result.sort(key=lambda item: (item.name.lower(), item.key))
    return result


def _group_key(exe_path: str, name: str, pid: int) -> str:
    """优先用 exe 完整路径分组；拿不到时退回进程名。"""
    exe = (exe_path or "").strip().lower()
    if exe:
        return exe
    label = (name or "").strip().lower()
    return label or f"pid:{pid}"
