"""自动变化收窄：只重读候选地址，按「变大 / 变小 / 没变 / 自动方向」过滤。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional, Sequence

from .scanner import ScanResult
from .value_types import Number, ValueType, values_equal


class ChangeMode(str, Enum):
    INCREASED = "increased"
    DECREASED = "decreased"
    UNCHANGED = "unchanged"
    AUTO = "auto"

    @property
    def label(self) -> str:
        return {
            ChangeMode.INCREASED: "变大了",
            ChangeMode.DECREASED: "变小了",
            ChangeMode.UNCHANGED: "没变",
            ChangeMode.AUTO: "自动方向",
        }[self]


@dataclass
class ChangeEntry:
    address: int
    old_value: Number
    new_value: Number
    value_type: ValueType

    @property
    def changed(self) -> bool:
        return not values_equal(self.new_value, self.old_value, self.value_type)

    @property
    def increased(self) -> bool:
        return self.new_value > self.old_value

    @property
    def delta(self) -> float:
        return float(self.new_value) - float(self.old_value)

    @property
    def hex_address(self) -> str:
        return f"0x{self.address:X}"


@dataclass
class MonitorResult:
    mode: ChangeMode
    before_count: int
    after_count: int
    entries: list[ChangeEntry] = field(default_factory=list)
    changed: list[ChangeEntry] = field(default_factory=list)
    direction: str = ""
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.after_count > 0


class ChangeMonitor:
    """候选池 + 变化过滤。

    - ``from_results``：已知初始值首扫后进入监听；
    - ``from_unknown``：不输入数值，采集全部对齐值作为起点；
    - ``filter`` 只重读候选地址，不重新扫描整个地址空间。
    """

    def __init__(
        self,
        reader,
        value_type: ValueType,
        candidates: Iterable[tuple[int, Number]],
        *,
        pool_limit: int = 50_000,
    ) -> None:
        self.reader = reader
        self.value_type = value_type
        self.pool_limit = pool_limit
        seen: dict[int, Number] = {}
        for address, value in candidates:
            if len(seen) >= pool_limit:
                break
            seen[int(address)] = value
        self._candidates: dict[int, Number] = seen
        self._last_result: Optional[MonitorResult] = None
        self.last_changes: list[ChangeEntry] = []

    # ------------------------------------------------------------------ 构造
    @classmethod
    def from_results(
        cls,
        reader,
        value_type: ValueType,
        results: Sequence[ScanResult],
        *,
        pool_limit: int = 50_000,
    ) -> "ChangeMonitor":
        return cls(
            reader,
            value_type,
            ((item.address, item.value) for item in results),
            pool_limit=pool_limit,
        )

    @classmethod
    def from_unknown(
        cls,
        reader,
        value_type: ValueType,
        *,
        pool_limit: int = 50_000,
        max_region_bytes: int = 0x800000,
        max_total_bytes: int = 0x8000000,
    ) -> "ChangeMonitor":
        """未知初始值：采集可读区间内所有按类型对齐的值（有上限）。"""
        size = value_type.size
        collected: list[tuple[int, Number]] = []
        total = 0
        for region in reader.readable_regions():
            if total >= max_total_bytes or len(collected) >= pool_limit:
                break
            length = min(region.size, max_region_bytes, pool_limit * size)
            try:
                data = reader.read(region.base, length)
            except Exception:
                continue
            total += length
            for offset in range(0, len(data) - size + 1, size):
                collected.append((region.base + offset, value_type.decode(data, offset)))
                if len(collected) >= pool_limit:
                    break
        return cls(reader, value_type, collected, pool_limit=pool_limit)

    # ------------------------------------------------------------------ 状态
    @property
    def count(self) -> int:
        return len(self._candidates)

    @property
    def candidates(self) -> list[tuple[int, Number]]:
        return sorted(self._candidates.items())

    @property
    def last_result(self) -> Optional[MonitorResult]:
        return self._last_result

    def _read_current(self) -> list[ChangeEntry]:
        entries: list[ChangeEntry] = []
        for address, old_value in self._candidates.items():
            try:
                raw = self.reader.read(address, self.value_type.size)
                new_value = self.value_type.decode(raw)
            except Exception:
                continue
            entries.append(ChangeEntry(address, old_value, new_value, self.value_type))
        return entries

    # ------------------------------------------------------------------ 监听
    def peek(self) -> list[ChangeEntry]:
        """只读一次当前值，供界面「最近变化」显示；不改变候选池。"""
        entries = self._read_current()
        changed = [item for item in entries if item.changed]
        self.last_changes = changed[-10:]
        return changed

    def filter(self, mode: ChangeMode) -> MonitorResult:
        """按变化方向过滤候选；AUTO 时自动选择变化更多的方向。"""
        before = self.count
        entries = self._read_current()
        changed = [item for item in entries if item.changed]
        if mode is ChangeMode.AUTO:
            increased = [item for item in changed if item.increased]
            decreased = [item for item in changed if not item.increased]
            if len(increased) > len(decreased):
                mode = ChangeMode.INCREASED
            elif len(decreased) > len(increased):
                mode = ChangeMode.DECREASED
            else:
                mode = ChangeMode.INCREASED if changed else ChangeMode.UNCHANGED
                # 方向不明确时保留全部变化项
                kept = changed
                self._candidates = {item.address: item.new_value for item in kept}
                result = MonitorResult(
                    mode=ChangeMode.AUTO,
                    before_count=before,
                    after_count=self.count,
                    entries=entries,
                    changed=changed,
                    direction="变化方向不明确，已保留全部变化项",
                    message=f"自动方向：保留 {self.count} 个变化候选",
                )
                self._finish(result)
                return result
            direction = mode.label
        else:
            direction = mode.label

        if mode is ChangeMode.INCREASED:
            kept = [item for item in changed if item.increased]
        elif mode is ChangeMode.DECREASED:
            kept = [item for item in changed if not item.increased]
        else:
            kept = [item for item in entries if not item.changed]

        self._candidates = {item.address: item.new_value for item in kept}
        result = MonitorResult(
            mode=mode,
            before_count=before,
            after_count=self.count,
            entries=entries,
            changed=changed,
            direction=direction,
            message=f"{direction}：候选 {before} → {self.count}",
        )
        self._finish(result)
        return result

    def _finish(self, result: MonitorResult) -> None:
        self.last_changes = result.changed[-10:]
        self._last_result = result

    def reset(self, value_type: Optional[ValueType] = None) -> None:
        self._candidates = {}
        self._last_result = None
        self.last_changes = []
        if value_type is not None:
            self.value_type = value_type
