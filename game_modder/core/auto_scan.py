"""自动定位流水线：多类型精确扫描 → 候选评分 → 继续收窄。

纯标准库实现，只依赖后端暴露的 ``readable_regions()`` / ``read()``，
因此可以在模拟后端上完整测试。
"""

from __future__ import annotations

import re
import threading
import time
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from .numparse import normalize_text
from .scanner import ScanProgress, ScanResult, Scanner
from .value_types import Number, ValueType, values_equal

# Windows 页保护 / 区间类型常量（与 backend/win32.py 保持一致，核心层不导入平台模块）
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
MEM_IMAGE = 0x100000
MEM_MAPPED = 0x40000

WRITABLE_PROTECTS = PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY
READONLY_PROTECTS = PAGE_READONLY | PAGE_EXECUTE_READ | 0x10 | 0x01

DEFAULT_TYPE_ORDER: tuple[ValueType, ...] = (
    ValueType.INT32,
    ValueType.UINT32,
    ValueType.INT64,
    ValueType.FLOAT,
    ValueType.DOUBLE,
)


@dataclass(frozen=True)
class AutoScanConfig:
    """自动扫描参数（界面设置页可调整类型顺序与启用项）。"""

    types: tuple[ValueType, ...] = DEFAULT_TYPE_ORDER
    stop_threshold: int = 200
    max_results: int = 200_000
    rank_limit: int = 2000
    display_limit: int = 200
    sample_delay: float = 0.01
    sample_rounds: int = 3
    neighbor_span: int = 0x40
    array_span: int = 0x100
    array_threshold: int = 8
    string_radius: int = 0x40
    strict_filters: bool = False

    def normalized_types(self) -> tuple[ValueType, ...]:
        seen: list[ValueType] = []
        for value_type in self.types:
            if value_type not in seen:
                seen.append(value_type)
        return tuple(seen) or DEFAULT_TYPE_ORDER


@dataclass
class AutoScanProgress:
    """跨类型扫描 / 排序 / AI 阶段的统一进度。"""

    stage: str
    message: str
    percent: int = 0
    type_index: int = 0
    type_count: int = 0
    type_label: str = ""
    scanned: int = 0
    total: int = 0
    found: int = 0


@dataclass
class RankedCandidate:
    """带评分与理由的候选地址。"""

    address: int
    value: Number
    value_type: ValueType
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    writable: bool = False
    stable: bool = False
    neighbors: int = 0
    aligned: bool = False

    @property
    def hex_address(self) -> str:
        return f"0x{self.address:016X}"

    def display_value(self) -> str:
        return self.value_type.format_value(self.value)

    def reason_text(self) -> str:
        return "；".join(self.reasons) or "无"


@dataclass
class AutoScanOutcome:
    """一次自动定位的完整结果。"""

    value: Number
    used_type: Optional[ValueType]
    candidates: list[RankedCandidate]
    total_found: int = 0
    type_counts: list[tuple[ValueType, int]] = field(default_factory=list)
    oversized: bool = False
    notes: list[str] = field(default_factory=list)
    ocr_text: str = ""
    llm: Optional[object] = None
    llm_error: str = ""
    cancelled: bool = False

    @property
    def best(self) -> Optional[RankedCandidate]:
        return self.candidates[0] if self.candidates else None

    @property
    def truncated(self) -> bool:
        return self.total_found > len(self.candidates)


@dataclass
class RefineResult:
    """「继续收窄」一轮的结果。"""

    kept: list[RankedCandidate]
    changed: int = 0
    unchanged: int = 0
    failed: int = 0
    message: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.kept)


class AutoScanEngine:
    """按配置的类型顺序依次精确扫描，命中进入合理区间后排序。"""

    def __init__(
        self,
        reader,
        config: Optional[AutoScanConfig] = None,
        progress: Optional[Callable[[AutoScanProgress], None]] = None,
    ) -> None:
        self.reader = reader
        self.config = config or AutoScanConfig()
        self._progress = progress
        self._cancel = threading.Event()
        self._scanner: Optional[Scanner] = None

    # ------------------------------------------------------------------ 控制
    def set_progress(self, callback: Optional[Callable[[AutoScanProgress], None]]) -> None:
        self._progress = callback

    def cancel(self) -> None:
        self._cancel.set()
        scanner = self._scanner
        if scanner is not None:
            scanner.cancel()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    # ------------------------------------------------------------------ 主流程
    def run(
        self,
        value: Number,
        *,
        ocr_text: str = "",
        process_name: str = "",
        window_title: str = "",
        llm_client=None,
    ) -> AutoScanOutcome:
        types = self.config.normalized_types()
        counts: list[tuple[ValueType, int]] = []
        notes: list[str] = []
        chosen_type: Optional[ValueType] = None
        chosen_results: list[ScanResult] = []
        oversized = False

        for index, value_type in enumerate(types, start=1):
            if self._cancel.is_set():
                return AutoScanOutcome(
                    value=value,
                    used_type=chosen_type,
                    candidates=[],
                    type_counts=counts,
                    oversized=oversized,
                    notes=notes,
                    ocr_text=ocr_text,
                    cancelled=True,
                )
            try:
                coerced = value_type.coerce(value)
            except ValueError as exc:
                counts.append((value_type, 0))
                notes.append(f"{value_type.value} 跳过：{exc}")
                self._emit(
                    AutoScanProgress(
                        stage="scan",
                        message=f"{value_type.label} 不适用，跳过",
                        percent=self._percent(index - 1, len(types), 0),
                        type_index=index,
                        type_count=len(types),
                        type_label=value_type.label,
                    )
                )
                continue

            scanner = Scanner(
                self.reader,
                value_type,
                max_results=self.config.max_results,
            )
            scanner.set_progress(lambda item, idx=index, vt=value_type: self._scan_progress(item, idx, len(types), vt))
            self._scanner = scanner
            try:
                results = scanner.first_scan(coerced)
            finally:
                self._scanner = None

            if self._cancel.is_set() or scanner.last_cancelled:
                return AutoScanOutcome(
                    value=value,
                    used_type=chosen_type,
                    candidates=[],
                    type_counts=counts,
                    oversized=oversized,
                    notes=notes,
                    ocr_text=ocr_text,
                    cancelled=True,
                )

            count = len(results)
            counts.append((value_type, count))
            self._emit(
                AutoScanProgress(
                    stage="scan",
                    message=f"{value_type.label} 命中 {count} 个",
                    percent=self._percent(index, len(types), 100),
                    type_index=index,
                    type_count=len(types),
                    type_label=value_type.label,
                    found=count,
                )
            )
            if count == 0:
                continue
            if count <= self.config.stop_threshold:
                chosen_type = value_type
                chosen_results = results
                oversized = False
                break
            # 命中过多：记下当前最小集合，继续尝试更窄的类型
            if chosen_type is None or count < len(chosen_results):
                chosen_type = value_type
                chosen_results = results
                oversized = True

        if chosen_type is None:
            return AutoScanOutcome(
                value=value,
                used_type=None,
                candidates=[],
                type_counts=counts,
                notes=notes,
                ocr_text=ocr_text,
                cancelled=self._cancel.is_set(),
            )

        if oversized:
            notes.append(
                f"{chosen_type.label} 命中 {len(chosen_results)} 个，超过 {self.config.stop_threshold} 个上限，"
                "已按「命中最少」的类型继续排序；建议用「继续收窄」"
            )
        self._emit(
            AutoScanProgress(
                stage="rank",
                message=f"正在为 {len(chosen_results)} 个候选评分…",
                percent=96,
                type_label=chosen_type.label,
                found=len(chosen_results),
            )
        )
        ranked = rank_candidates(self.reader, chosen_results, self.config)
        outcome = AutoScanOutcome(
            value=value,
            used_type=chosen_type,
            candidates=ranked[: self.config.display_limit],
            total_found=len(chosen_results),
            type_counts=counts,
            oversized=oversized,
            notes=notes,
            ocr_text=ocr_text,
        )

        if llm_client is not None and outcome.candidates:
            self._emit(
                AutoScanProgress(
                    stage="llm",
                    message="正在请求 AI 排序建议（只发送候选摘要）…",
                    percent=98,
                    type_label=chosen_type.label,
                    found=len(chosen_results),
                )
            )
            try:
                suggestion = llm_client.suggest(
                    process_name=process_name,
                    window_title=window_title,
                    ocr_text=ocr_text,
                    candidates=outcome.candidates,
                )
            except Exception as exc:  # 客户端内部已兜底，这里再兜一层
                suggestion = None
                outcome.llm_error = f"AI 调用异常：{exc}"
            if suggestion is not None:
                if getattr(suggestion, "ok", False):
                    outcome.llm = suggestion
                    outcome.candidates = apply_llm_ranking(outcome.candidates, getattr(suggestion, "ranking", []))
                    if getattr(suggestion, "type_hint", ""):
                        outcome.notes.append(f"AI 类型判断：{suggestion.type_hint}")
                else:
                    outcome.llm_error = getattr(suggestion, "error", "") or "AI 建议不可用"
        return outcome

    # ------------------------------------------------------------------ 内部
    def _scan_progress(self, progress: ScanProgress, index: int, total: int, value_type: ValueType) -> None:
        self._emit(
            AutoScanProgress(
                stage="scan",
                message=(
                    f"扫描 {value_type.label}（{index}/{total}）："
                    f"{progress.percent}%，命中 {progress.found} 个"
                ),
                percent=self._percent(index - 1, total, progress.percent),
                type_index=index,
                type_count=total,
                type_label=value_type.label,
                scanned=progress.scanned,
                total=progress.total,
                found=progress.found,
            )
        )

    @staticmethod
    def _percent(finished: int, total: int, current: int) -> int:
        if total <= 0:
            return 0
        value = (finished + max(0, min(100, current)) / 100.0) / total * 100.0
        return max(0, min(99, int(value)))

    def _emit(self, progress: AutoScanProgress) -> None:
        callback = self._progress
        if callback is None:
            return
        try:
            callback(progress)
        except Exception:
            pass


# ---------------------------------------------------------------------- 评分
def rank_candidates(
    reader,
    results: Sequence[ScanResult],
    config: Optional[AutoScanConfig] = None,
) -> list[RankedCandidate]:
    """按可写页、采样变化、邻近同值、对齐、数组/栈/字符串特征打分并排序。

    ``strict_filters=True`` 时先排除栈区 / 映射区 / 只读页 / 紧邻字符串的候选，
    再进入评分；默认关闭以保持旧行为。
    """
    config = config or AutoScanConfig()
    if not results:
        return []
    pool_source = list(results)
    if config.strict_filters:
        filtered = filter_candidates(reader, pool_source, config)
        if filtered:
            pool_source = filtered
    pool = sorted(pool_source, key=lambda item: item.address)[: max(1, config.rank_limit)]
    regions = _collect_regions(reader)
    bases = [item.base for item in regions]
    stacks = _stack_ranges(reader)
    samples = _read_sample_rounds(reader, pool, config)
    addresses = [item.address for item in pool]

    ranked: list[RankedCandidate] = []
    for index, item in enumerate(pool):
        address = item.address
        size = item.value_type.size
        region = _region_at(regions, bases, address)
        writable = _is_writable(region)
        region_text = _describe_region(region, writable)
        region_type = int(getattr(region, "region_type", 0) or 0)
        in_stack = any(start <= address < end for start, end in stacks)
        mapped = bool(region_type & MEM_MAPPED)
        near_string = _near_string(reader, address, size, config.string_radius)

        values = [sample.get(address) for sample in samples]
        present = [value for value in values if value is not None]
        stable = len(present) == len(samples) and all(
            values_equal(value, present[0], item.value_type) for value in present[1:]
        )
        modified = len(present) >= 2 and any(
            not values_equal(value, present[0], item.value_type) for value in present[1:]
        )
        current_value = present[-1] if present else item.value

        lo = bisect_left(addresses, address - config.neighbor_span)
        hi = bisect_right(addresses, address + config.neighbor_span)
        neighbors = 0
        for other in range(lo, hi):
            if other == index:
                continue
            if values_equal(pool[other].value, item.value, item.value_type):
                neighbors += 1

        array_lo = bisect_left(addresses, address - config.array_span)
        array_hi = bisect_right(addresses, address + config.array_span)
        array_hits = 0
        contiguous = 0
        run = 0
        previous = None
        for other in range(array_lo, array_hi):
            if other == index:
                continue
            if values_equal(pool[other].value, item.value, item.value_type):
                array_hits += 1
                candidate_address = pool[other].address
                if previous is not None and candidate_address - previous == size:
                    run += 1
                else:
                    run = 1
                previous = candidate_address
                contiguous = max(contiguous, run)
        array_like = array_hits >= config.array_threshold or contiguous >= 4

        aligned_type = address % size == 0
        aligned_16 = address % 16 == 0

        score = 10
        reasons: list[str] = []
        if writable:
            score += 35
        reasons.append(region_text)
        if in_stack:
            score -= 40
            reasons.append("位于线程栈（已降权）")
        if mapped:
            score -= 25
            reasons.append("位于映射区 MEM_MAPPED（已降权）")
        if near_string:
            score -= 30
            reasons.append("紧邻字符串常量，疑似文本数据（已降权）")
        if array_like:
            score -= 30
            reasons.append(
                f"±0x{config.array_span:X} 内有 {array_hits} 个同值 / 连续序列，疑似数组或结构体（已降权）"
            )
        if modified:
            score += 15
            reasons.append("短时间多次采样中发生变化（更像真实数据，加分）")
        elif stable:
            score += 10
            reasons.append("短时间多次采样值稳定")
        else:
            reasons.append("部分采样读取失败")
        if neighbors:
            score += min(20, 10 + 5 * (neighbors - 1))
            reasons.append(f"附近有 {neighbors} 个同值候选")
        else:
            reasons.append("附近没有同值候选")
        if aligned_type:
            score += 5
        if aligned_16:
            score += 5
            reasons.append("地址 16 字节对齐")
        elif aligned_type:
            reasons.append("地址按类型对齐")
        else:
            reasons.append("地址未对齐")

        ranked.append(
            RankedCandidate(
                address=address,
                value=current_value,
                value_type=item.value_type,
                score=max(0, min(100, score)),
                reasons=reasons,
                writable=writable,
                stable=stable,
                neighbors=neighbors,
                aligned=aligned_type,
            )
        )

    ranked.sort(key=lambda item: (-item.score, item.address))
    return ranked


def filter_candidates(
    reader,
    results: Sequence[ScanResult],
    config: Optional[AutoScanConfig] = None,
) -> list[ScanResult]:
    """评分前的硬过滤：栈区、映射区、只读页、紧邻字符串常量。"""
    config = config or AutoScanConfig()
    regions = _collect_regions(reader)
    bases = [item.base for item in regions]
    stacks = _stack_ranges(reader)
    kept: list[ScanResult] = []
    for item in results:
        address = item.address
        if any(start <= address < end for start, end in stacks):
            continue
        region = _region_at(regions, bases, address)
        if region is not None:
            protect = int(getattr(region, "protect", 0) or 0)
            region_type = int(getattr(region, "region_type", 0) or 0)
            if region_type & MEM_MAPPED:
                continue
            if region_type & MEM_IMAGE:
                continue
            if not _is_writable(region) and (protect & READONLY_PROTECTS):
                continue
        if _near_string(reader, address, item.value_type.size, config.string_radius):
            continue
        kept.append(item)
    return kept


def apply_llm_ranking(candidates: Sequence[RankedCandidate], ranking: Sequence[int]) -> list[RankedCandidate]:
    """按 AI 给出的地址顺序重排（只认识的地址提前，其余保持规则顺序）。"""
    order = {int(address): index for index, address in enumerate(ranking or [])}
    if not order:
        return list(candidates)
    known = [item for item in candidates if item.address in order]
    rest = [item for item in candidates if item.address not in order]
    known.sort(key=lambda item: (order[item.address], -item.score))
    return known + rest


def refine_candidates(
    reader,
    candidates: Sequence[RankedCandidate],
    *,
    sample_delay: float = 0.0,
) -> RefineResult:
    """「继续收窄」：重读候选当前值，只保留发生变化的地址。"""
    if sample_delay > 0:
        time.sleep(sample_delay)
    changed: list[RankedCandidate] = []
    unchanged = 0
    failed = 0
    for item in candidates:
        try:
            raw = reader.read(item.address, item.value_type.size)
            current = item.value_type.decode(raw)
        except Exception:
            failed += 1
            continue
        if values_equal(current, item.value, item.value_type):
            unchanged += 1
            continue
        changed.append(
            RankedCandidate(
                address=item.address,
                value=current,
                value_type=item.value_type,
                score=item.score,
                reasons=list(item.reasons),
                writable=item.writable,
                stable=item.stable,
                neighbors=item.neighbors,
                aligned=item.aligned,
            )
        )
    message = ""
    if not changed:
        message = "未检测到候选地址的值发生变化"
        if unchanged:
            message += f"（{unchanged} 个地址数值未变）"
        if failed:
            message += f"，{failed} 个地址读取失败"
        message += "；请回游戏改变数值后再试"
    return RefineResult(
        kept=changed,
        changed=len(changed),
        unchanged=unchanged,
        failed=failed,
        message=message,
    )


# ---------------------------------------------------------------------- 命名
_NUMBER_IN_TEXT = re.compile(r"[+\-]?\d[\d,，.\s]*\d|[+\-]?\d")
_NAME_EDGE = re.compile(r"^[\s:：=＝\-—|/\\()（）\[\]【】<>《》$¥€£]+|[\s:：=＝\-—|/\\()（）\[\]【】<>《》$¥€£]+$")
_HAS_WORD = re.compile(r"[A-Za-z\u4e00-\u9fff]")


def suggest_entry_name(ocr_text: str, fallback: str = "数值") -> str:
    """从 OCR 文本里取数字之外的上下文作为地址簿名称。"""
    cleaned = _NUMBER_IN_TEXT.sub(" ", normalize_text(ocr_text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = _NAME_EDGE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned or not _HAS_WORD.search(cleaned):
        return fallback
    return cleaned[:16]


# ---------------------------------------------------------------------- 区间工具
def _collect_regions(reader) -> list:
    try:
        regions = [region for region in reader.readable_regions() if getattr(region, "readable", True)]
    except Exception:
        return []
    regions.sort(key=lambda item: item.base)
    return regions


def _region_at(regions: Sequence, bases: Sequence[int], address: int):
    if not regions:
        return None
    index = bisect_right(bases, address) - 1
    if index < 0:
        return None
    region = regions[index]
    if address < region.base + region.size:
        return region
    return None


def _is_writable(region) -> bool:
    if region is None:
        return False
    protect = int(getattr(region, "protect", 0) or 0)
    region_type = int(getattr(region, "region_type", 0) or 0)
    if region_type & MEM_IMAGE:
        return False
    return bool(protect & WRITABLE_PROTECTS)


def _describe_region(region, writable: bool) -> str:
    if region is None:
        return "未找到内存区间信息"
    protect = int(getattr(region, "protect", 0) or 0)
    if writable:
        return "位于可写数据页"
    if protect & READONLY_PROTECTS or getattr(region, "region_type", 0) & MEM_IMAGE:
        return "位于只读 / 映像页（更可能是常量或代码数据）"
    return "位于不可写页"


def _stack_ranges(reader) -> list[tuple[int, int]]:
    try:
        return list(reader.stack_ranges())
    except Exception:
        return []


def _read_sample_rounds(reader, results: Sequence[ScanResult], config: AutoScanConfig) -> list[dict[int, Number]]:
    rounds = max(1, int(config.sample_rounds))
    samples: list[dict[int, Number]] = []
    for index in range(rounds):
        if index and config.sample_delay > 0:
            time.sleep(config.sample_delay)
        values: dict[int, Number] = {}
        for item in results:
            try:
                raw = reader.read(item.address, item.value_type.size)
                values[item.address] = item.value_type.decode(raw)
            except Exception:
                continue
        samples.append(values)
    return samples


def _near_string(reader, address: int, size: int, radius: int) -> bool:
    """候选附近是否有明显 ASCII / UTF-16 字符串常量。"""
    if radius <= 0:
        return False
    start = max(0, address - radius)
    length = radius * 2 + size
    try:
        data = bytearray(reader.read(start, length))
    except Exception:
        return False
    relative = address - start
    for index in range(relative, min(len(data), relative + size)):
        data[index] = 0
    text = bytes(data).decode("latin-1")
    if re.search(r"[\x20-\x7e]{4,}", text):
        return True
    for index in range(0, len(data) - 3, 2):
        if (
            0x20 <= data[index] <= 0x7E
            and data[index + 1] == 0
            and 0x20 <= data[index + 2] <= 0x7E
            and data[index + 3] == 0
        ):
            return True
    return False
