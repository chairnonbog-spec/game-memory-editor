"""OCR 链路编排：截图 -> 预处理 -> 识别 -> 数值解析 -> 可直接用于扫描的数值。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..core.numparse import ParseResult, parse_number
from .engines import NullEngine, OcrEngine, create_engine
from .preprocess import PreprocessOptions


@dataclass
class OcrReadout:
    """一次取词结果。"""

    engine: str
    text: str
    parse: ParseResult
    attempts: int = 1
    notes: list[str] = field(default_factory=list)

    @property
    def value(self):
        return self.parse.value

    @property
    def ok(self) -> bool:
        return self.parse.value is not None

    def describe(self) -> str:
        if self.ok:
            return f"识别结果：{self.text} -> {self.parse.value}"
        return f"识别失败：{self.text or '（空文本）'}；{'；'.join(self.parse.notes) or '未知原因'}"


def read_number(
    image,
    engine: Optional[OcrEngine] = None,
    *,
    prefer_float: bool = False,
    max_attempts: int = 2,
) -> OcrReadout:
    """对截图执行完整 OCR + 解析流程。

    识别为空或解析失败时，会换一组预处理参数再试一次（最多 ``max_attempts`` 次）。
    """
    if engine is None:
        engine = create_engine()
    if isinstance(engine, NullEngine) or not engine.available():
        raise RuntimeError("没有可用的 OCR 引擎，请安装 tesseract 或 winsdk")

    attempts_options: list[PreprocessOptions] = []
    base = engine.preprocess_options()
    attempts_options.append(base)
    attempts_options.append(
        PreprocessOptions(
            scale=max(2, base.scale),
            min_height=max(96, base.min_height),
            threshold=max(100, base.threshold - 35),
            invert=base.invert,
            auto_invert=base.auto_invert,
            padding=base.padding,
        )
    )

    last_text = ""
    last_parse: Optional[ParseResult] = None
    notes: list[str] = []
    used = 0
    for index in range(max(1, min(max_attempts, len(attempts_options)))):
        used = index + 1
        prepared = image if not engine.needs_preprocess else engine.prepare_with(image, attempts_options[index])
        text = ""
        try:
            text = engine.recognize(prepared)
        except Exception as exc:
            notes.append(f"第 {used} 次识别异常：{exc}")
            continue
        last_text = text
        result = parse_number(text, prefer_float=prefer_float)
        last_parse = result
        if result.value is not None:
            return OcrReadout(engine=engine.label, text=text, parse=result, attempts=used, notes=notes)
        notes.extend(result.notes)
        # 内置模板引擎不依赖预处理参数，没必要重复
        if not engine.needs_preprocess:
            break

    assert last_parse is not None or last_text == ""
    if last_parse is None:
        last_parse = parse_number(last_text, prefer_float=prefer_float)
    return OcrReadout(engine=engine.label, text=last_text, parse=last_parse, attempts=used, notes=notes)
