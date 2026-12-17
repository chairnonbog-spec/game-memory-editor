"""内存扫描器：首次精确扫描 + 再次扫描收窄。

设计要点：
- 只依赖 ``readable_regions()`` / ``read()`` 两个方法，平台相关实现放在 backend 层；
- 首次扫描走「字节模式搜索」，速度由 C 层 ``bytes.find`` 保证；
- 再次扫描按候选地址批量读取（合并相邻地址，减少 ReadProcessMemory 次数）；
- 分块 + 线程池 + 原子进度 + 可取消。
"""

from __future__ import annotations

import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterable, Optional, Protocol, Sequence

from .errors import ScanCancelled, ScanError
from .value_types import Number, ValueType, values_equal


class RegionLike(Protocol):
    """扫描器需要的内存区间最小接口。"""

    base: int
    size: int
    readable: bool


class MemoryReader(Protocol):
    """扫描器需要的读取接口。"""

    def readable_regions(self) -> Iterable[RegionLike]: ...

    def read(self, address: int, size: int) -> bytes: ...


class ScanMode(str, Enum):
    """再次扫描的比较方式。"""

    EXACT = "exact"
    CHANGED = "changed"
    UNCHANGED = "unchanged"
    INCREASED = "increased"
    DECREASED = "decreased"

    @property
    def label(self) -> str:
        return {
            "exact": "精确值",
            "changed": "已变化",
            "unchanged": "未变化",
            "increased": "变大了",
            "decreased": "变小了",
        }[self.value]


@dataclass(frozen=True)
class ScanResult:
    """一条扫描命中。"""

    address: int
    value: Number
    value_type: ValueType
    raw: bytes = b""

    @property
    def hex_address(self) -> str:
        return f"0x{self.address:016X}"

    def display_value(self) -> str:
        return self.value_type.format_value(self.value)


@dataclass
class ScanProgress:
    """扫描进度（回调到 UI 线程前请自行转成信号）。"""

    scanned: int
    total: int
    found: int
    scanning: bool = True

    @property
    def percent(self) -> int:
        if self.total <= 0:
            return 100
        return min(100, int(self.scanned * 100 / self.total))


class _StopScan(Exception):
    """内部使用：结果数达到上限。"""


class Scanner:
    """针对单一数值类型的扫描器。

    一次扫描流程：``first_scan(value)`` -> 修改游戏内数值 -> ``rescan(mode)`` ...
    ``results`` 始终保存当前候选集合。
    """

    DEFAULT_CHUNK = 2 * 1024 * 1024
    MAX_CHUNK = 16 * 1024 * 1024

    def __init__(
        self,
        reader: MemoryReader,
        value_type: ValueType,
        *,
        chunk_size: int = DEFAULT_CHUNK,
        max_threads: int = 4,
        max_results: int = 200_000,
        progress: Optional[Callable[[ScanProgress], None]] = None,
    ) -> None:
        self._reader = reader
        self.value_type = value_type
        self.max_results = max(1, int(max_results))
        self.max_threads = max(1, int(max_threads))
        item = value_type.size
        chunk = max(item * 16, min(int(chunk_size), self.MAX_CHUNK))
        # 确保分块大小是元素大小的整数倍，避免跨块元素被漏掉
        self.chunk_size = chunk - (chunk % item) or item * 16
        self._progress = progress
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._results: list[ScanResult] = []
        self._scanned = 0
        self._total = 0
        self._stop = threading.Event()
        self.last_mode: Optional[ScanMode] = None
        self.last_cancelled = False
        self.limit_reached = False
        self.read_errors = 0
        self.last_duration_ms: int = 0

    # ------------------------------------------------------------------ 状态
    @property
    def results(self) -> list[ScanResult]:
        return self._results

    @property
    def result_count(self) -> int:
        return len(self._results)

    def reset(self) -> None:
        """清空候选集合，准备新一轮首次扫描。"""
        self._results = []
        self.last_mode = None

    def set_progress(self, callback: Optional[Callable[[ScanProgress], None]]) -> None:
        """换一个进度回调（例如绑定到 Qt 信号发射器）。"""
        self._progress = callback

    def cancel(self) -> None:
        """请求取消当前扫描（线程安全）。"""
        self._cancel.set()
        self._stop.set()

    # ------------------------------------------------------------------ 首次扫描
    def first_scan(self, value: Number) -> list[ScanResult]:
        """全内存精确扫描。"""
        target = self.value_type.coerce(value)
        pattern = self.value_type.encode(target)
        self._begin()

        try:
            regions = self._collect_regions()
        except Exception as exc:  # 平台层异常统一转成 ScanError
            raise ScanError(f"枚举内存区间失败：{exc}") from exc

        self._total = sum(r.size for r in regions)
        self._emit(force=True)
        limit_reached = False

        if regions:
            try:
                with ThreadPoolExecutor(max_workers=min(self.max_threads, len(regions))) as pool:
                    futures = [pool.submit(self._scan_region, region, pattern) for region in regions]
                    for future in as_completed(futures):
                        try:
                            future.result()
                        except _StopScan:
                            limit_reached = True
                            self._stop.set()
                        except ScanCancelled:
                            self._stop.set()
                        except Exception as exc:  # 单个区间失败不影响整体
                            self._note_error(exc)
            finally:
                self._cancel.clear()

        self.limit_reached = limit_reached
        self.last_cancelled = self._stop.is_set() or limit_reached
        self._emit(force=True, scanning=False)
        self.last_mode = ScanMode.EXACT
        return self._results

    def _collect_regions(self) -> list[RegionLike]:
        item = self.value_type.size
        regions = []
        for region in self._reader.readable_regions():
            if not getattr(region, "readable", True):
                continue
            if region.size < item:
                continue
            regions.append(region)
        return regions

    def _scan_region(self, region: RegionLike, pattern: bytes) -> None:
        item = self.value_type.size
        base = region.base
        end = base + region.size
        # 把起始地址对齐到元素大小，保证命中地址是对齐的
        cursor = base + ((-base) % item)
        chunk = self.chunk_size
        local: list[ScanResult] = []

        while cursor < end:
            if self._cancel.is_set() or self._stop.is_set():
                if self._stop.is_set() and not self._cancel.is_set():
                    raise _StopScan
                raise ScanCancelled("扫描已取消")
            length = min(chunk, end - cursor)
            length -= length % item
            if length < item:
                break
            try:
                buffer = self._reader.read(cursor, length)
            except Exception as exc:
                self._note_error(exc)
                cursor += length
                continue
            if not buffer:
                # 读到 0 字节：跳过本块，避免死循环
                cursor += length
                continue
            # 只处理完整的元素，部分读取时下次从下一个对齐地址继续
            usable = len(buffer) - (len(buffer) % item)
            if usable <= 0:
                cursor += length
                continue
            buffer = buffer[:usable]
            index = buffer.find(pattern)
            while index != -1:
                if index % item == 0:
                    value = self.value_type.decode(buffer, index)
                    local.append(
                        ScanResult(
                            address=cursor + index,
                            value=value,
                            value_type=self.value_type,
                            raw=buffer[index : index + item],
                        )
                    )
                index = buffer.find(pattern, index + 1)
            self._advance(usable)
            cursor += usable
            if local and len(local) >= 4096:
                if not self._merge(local):
                    raise _StopScan
                local = []
        if local:
            self._merge(local)

    def _merge(self, items: list[ScanResult]) -> bool:
        """把一批命中合并进结果集；返回 False 表示已达上限。"""
        with self._lock:
            room = self.max_results - len(self._results)
            if room <= 0:
                return False
            if len(items) > room:
                self._results.extend(items[:room])
                return False
            self._results.extend(items)
            return True

    def _advance(self, count: int) -> None:
        with self._lock:
            self._scanned += count
        self._emit()

    def _note_error(self, exc: Exception) -> None:
        # 单个区间读取失败很常见（保护页 / 进程退出），这里只做轻量记录
        self.read_errors = getattr(self, "read_errors", 0) + 1

    # ------------------------------------------------------------------ 再次扫描
    def rescan(self, mode: ScanMode, value: Optional[Number] = None) -> list[ScanResult]:
        """在现有候选集合里按条件收窄。"""
        if not self._results:
            raise ScanError("当前没有候选结果，请先执行首次扫描")
        previous = list(self._results)
        target: Optional[Number] = None
        if mode is ScanMode.EXACT:
            if value is None:
                raise ScanError("「精确值」扫描需要提供一个数值")
            target = self.value_type.coerce(value)

        self._begin(keep_results=previous)
        self._total = len(previous)
        self._emit(force=True)
        addresses = [item.address for item in previous]
        values = self._read_batch(addresses)
        kept: list[ScanResult] = []
        cancelled = False

        for index, item in enumerate(previous):
            if self._cancel.is_set():
                cancelled = True
                break
            raw = values.get(item.address)
            if raw is None:
                self._advance(1)
                continue
            try:
                current = self.value_type.decode(raw)
            except ValueError:
                self._advance(1)
                continue
            if self._keep(item, current, mode, target):
                kept.append(
                    ScanResult(
                        address=item.address,
                        value=current,
                        value_type=self.value_type,
                        raw=raw,
                    )
                )
            self._advance(1)

        with self._lock:
            self._results = kept
        self._cancel.clear()
        self.last_mode = mode
        self.last_cancelled = cancelled
        self._emit(force=True, scanning=False)
        return kept

    def _keep(self, item: ScanResult, current: Number, mode: ScanMode, target: Optional[Number]) -> bool:
        if mode is ScanMode.EXACT:
            assert target is not None
            return values_equal(current, target, self.value_type)
        if mode is ScanMode.UNCHANGED:
            return values_equal(current, item.value, self.value_type)
        if mode is ScanMode.CHANGED:
            return not values_equal(current, item.value, self.value_type)
        if mode is ScanMode.INCREASED:
            return current > item.value
        if mode is ScanMode.DECREASED:
            return current < item.value
        raise ScanError(f"未知扫描模式：{mode}")

    def _read_batch(self, addresses: Sequence[int], max_span: int = 0x10000, max_items: int = 512) -> dict[int, bytes]:
        """批量读取候选地址，把相邻地址合并成一次读取。"""
        item = self.value_type.size
        ordered = sorted(set(addresses))
        result: dict[int, bytes] = {}
        index = 0
        total = len(ordered)

        while index < total:
            start = ordered[index]
            count = 1
            last = start + item
            while index + count < total and count < max_items:
                nxt = ordered[index + count]
                if nxt < last or nxt + item - start > max_span:
                    break
                last = nxt + item
                count += 1
            span = last - start
            try:
                data = self._reader.read(start, span)
            except Exception:
                data = b""
            if len(data) < span:
                for addr in ordered[index : index + count]:
                    if addr - start + item <= len(data):
                        result[addr] = data[addr - start : addr - start + item]
                # 单条回退，尽量不丢候选
                for addr in ordered[index : index + count]:
                    if addr in result:
                        continue
                    try:
                        result[addr] = self._reader.read(addr, item)
                    except Exception:
                        continue
            else:
                for addr in ordered[index : index + count]:
                    offset = addr - start
                    result[addr] = data[offset : offset + item]
            index += count
        return result

    # ------------------------------------------------------------------ 内部工具
    def _begin(self, keep_results: Optional[list[ScanResult]] = None) -> None:
        self._cancel.clear()
        self._stop.clear()
        self._scanned = 0
        self._total = 0
        self.last_cancelled = False
        self.read_errors = 0
        if keep_results is None:
            self._results = []

    def _emit(self, *, force: bool = False, scanning: bool = True) -> None:
        callback = self._progress
        if callback is None:
            return
        with self._lock:
            scanned = self._scanned
            total = self._total
            found = len(self._results)
        progress = ScanProgress(scanned=scanned, total=total, found=found, scanning=scanning)
        # 只在百分比变化时回调，避免刷爆 UI 事件队列
        last = getattr(self, "_last_percent", None)
        current = progress.percent
        if not force and last == current:
            return
        self._last_percent = current
        try:
            callback(progress)
        except Exception:
            pass


def format_bytes(size: int) -> str:
    """人类可读的字节数，界面与日志共用。"""
    if size < 1024:
        return f"{size} B"
    units = ["KB", "MB", "GB", "TB"]
    value = float(size)
    for unit in units:
        value /= 1024.0
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}"
    return f"{size} B"


def safe_float(value: Number) -> float:
    return float(value) if not math.isnan(float(value)) else 0.0
