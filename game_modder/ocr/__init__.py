"""OCR 子包：截图预处理、识别引擎与数值解析编排。"""

from .engines import (
    GlyphTemplateEngine,
    NullEngine,
    OcrEngine,
    TesseractEngine,
    WindowsOcrEngine,
    all_engines,
    create_engine,
)
from .pipeline import OcrReadout, read_number
from .preprocess import PreprocessOptions, prepare_for_ocr

__all__ = [
    "GlyphTemplateEngine",
    "NullEngine",
    "OcrEngine",
    "OcrReadout",
    "PreprocessOptions",
    "TesseractEngine",
    "WindowsOcrEngine",
    "all_engines",
    "create_engine",
    "prepare_for_ocr",
    "read_number",
]
