"""OCR 引擎封装。

三个实现：
- ``windows``：Windows 10/11 原生 OCR（winsdk / winrt，可选依赖，识别质量最好）；
- ``tesseract``：pytesseract + 本机 tesseract 可执行文件（跨平台）；
- ``glyph``：内置数字模板匹配（纯 Pillow，实验性，作为无依赖兜底，也用于自动化测试）。

引擎接口保持一致，UI 只依赖 :class:`OcrEngine`。
"""

from __future__ import annotations

import os
import shutil
import tempfile
from abc import ABC, abstractmethod
from typing import Optional

from ..core.errors import OcrError
from .glyph import GlyphTemplateEngine
from .preprocess import PreprocessOptions, prepare_for_ocr, require_pillow


class OcrEngine(ABC):
    """OCR 引擎接口。"""

    key: str = "base"
    label: str = "抽象引擎"
    needs_preprocess: bool = True

    @abstractmethod
    def available(self) -> bool:
        """依赖是否就绪。"""

    @abstractmethod
    def recognize(self, image) -> str:
        """识别图像中的文本（未做数值解析）。"""

    def preprocess_options(self) -> PreprocessOptions:
        return PreprocessOptions()

    def prepare(self, image):
        if not self.needs_preprocess:
            return image
        return prepare_for_ocr(image, self.preprocess_options())

    def prepare_with(self, image, options: PreprocessOptions):
        """用指定参数预处理（供多轮尝试使用）。"""
        if not self.needs_preprocess:
            return image
        return prepare_for_ocr(image, options)

    def recognize_prepared(self, image) -> str:
        """先做统一预处理再识别。"""
        return self.recognize(self.prepare(image))

    def __str__(self) -> str:
        return self.label


class TesseractEngine(OcrEngine):
    """pytesseract 引擎，只识别数字与少量符号。"""

    key = "tesseract"
    label = "Tesseract OCR"
    needs_preprocess = True

    CONFIG = "--psm 7 -c tessedit_char_whitelist=0123456789.,-+ "
    CONFIG_FALLBACK = "--psm 6 -c tessedit_char_whitelist=0123456789.,-+ "

    def __init__(self) -> None:
        self._checked = False
        self._ok = False

    def available(self) -> bool:
        if self._checked:
            return self._ok
        self._checked = True
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            self._ok = False
            return False
        try:
            import pytesseract

            pytesseract.get_tesseract_version()
            self._ok = True
        except Exception:
            # Windows 常见安装路径兜底
            candidates = [
                os.environ.get("TESSERACT_CMD", ""),
                r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            ]
            executable = shutil.which("tesseract")
            if not executable:
                executable = next((path for path in candidates if path and os.path.exists(path)), None)
            if executable:
                import pytesseract

                pytesseract.pytesseract.tesseract_cmd = executable
                self._ok = True
            else:
                self._ok = False
        return self._ok

    def preprocess_options(self) -> PreprocessOptions:
        return PreprocessOptions(scale=3, min_height=120, threshold=155)

    def recognize(self, image) -> str:
        if not self.available():
            raise OcrError("Tesseract OCR 不可用：请安装 pytesseract 与 tesseract 程序")
        import pytesseract

        text = pytesseract.image_to_string(image, config=self.CONFIG)
        if not text.strip():
            text = pytesseract.image_to_string(image, config=self.CONFIG_FALLBACK)
        return " ".join(text.split())


class WindowsOcrEngine(OcrEngine):
    """Windows.Media.Ocr 原生引擎（需要 winsdk 或 winrt）。"""

    key = "windows"
    label = "Windows 原生 OCR"
    needs_preprocess = True

    def available(self) -> bool:
        if os.name != "nt":
            return False
        return self._load_api() is not None

    @staticmethod
    def _load_api():
        try:
            from winsdk.windows.graphics.imaging import BitmapDecoder  # type: ignore
            from winsdk.windows.media.ocr import OcrEngine as WinOcr  # type: ignore
            from winsdk.windows.storage import FileAccessMode, StorageFile  # type: ignore

            return {
                "BitmapDecoder": BitmapDecoder,
                "OcrEngine": WinOcr,
                "StorageFile": StorageFile,
                "FileAccessMode": FileAccessMode,
            }
        except Exception:
            pass
        try:
            from winrt.windows.graphics.imaging import BitmapDecoder  # type: ignore
            from winrt.windows.media.ocr import OcrEngine as WinOcr  # type: ignore
            from winrt.windows.storage import FileAccessMode, StorageFile  # type: ignore

            return {
                "BitmapDecoder": BitmapDecoder,
                "OcrEngine": WinOcr,
                "StorageFile": StorageFile,
                "FileAccessMode": FileAccessMode,
            }
        except Exception:
            return None

    def recognize(self, image) -> str:
        api = self._load_api()
        if api is None:
            raise OcrError("Windows 原生 OCR 不可用：请安装 winsdk（pip install winsdk）")
        require_pillow()
        import asyncio

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
            path = handle.name
        try:
            image.convert("RGB").save(path, "PNG")
            return asyncio.run(self._recognize_path(api, path))
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    @staticmethod
    async def _recognize_path(api, path: str) -> str:
        file = await api["StorageFile"].get_file_from_path_async(path)
        stream = await file.open_async(api["FileAccessMode"].READ)
        decoder = await api["BitmapDecoder"].create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()
        engine = api["OcrEngine"].try_create_from_user_profile_languages()
        if engine is None:
            return ""
        result = await engine.recognize_async(bitmap)
        return " ".join(line.text for line in result.lines).strip()


class NullEngine(OcrEngine):
    """占位引擎：任何调用都报错，用于提示用户安装 OCR 依赖。"""

    key = "none"
    label = "未配置 OCR"
    needs_preprocess = False

    def available(self) -> bool:
        return False

    def recognize(self, image) -> str:
        raise OcrError("没有可用的 OCR 引擎，请安装 tesseract 或 winsdk")


def all_engines() -> list[OcrEngine]:
    """按推荐优先级返回全部引擎实例。"""
    return [WindowsOcrEngine(), TesseractEngine(), GlyphTemplateEngine()]


def create_engine(prefer: Optional[str] = None) -> OcrEngine:
    """创建并返回一个可用的 OCR 引擎；都不满足时返回 NullEngine。"""
    engines = all_engines()
    if prefer:
        for engine in engines:
            if engine.key == prefer:
                return engine
        raise OcrError(f"未知 OCR 引擎：{prefer}")
    for engine in engines:
        try:
            if engine.available():
                return engine
        except Exception:
            continue
    return NullEngine()


__all__ = [
    "OcrEngine",
    "TesseractEngine",
    "WindowsOcrEngine",
    "GlyphTemplateEngine",
    "NullEngine",
    "all_engines",
    "create_engine",
]
