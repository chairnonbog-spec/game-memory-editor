"""OCR 链路：合成截图 -> 预处理 -> 识别 -> 数值解析 -> 扫描命中。"""

from __future__ import annotations

import pytest

from game_modder.core.value_types import ValueType
from game_modder.ocr.engines import GlyphTemplateEngine, OcrEngine, TesseractEngine
from game_modder.ocr.pipeline import read_number
from game_modder.ocr.preprocess import PreprocessOptions, prepare_for_ocr

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    Image = None

pytestmark = pytest.mark.skipif(Image is None, reason="需要 Pillow 生成合成截图")


def render_text(text: str, *, size: int = 48, background=(26, 30, 40), foreground=(238, 242, 250)):
    """合成一张类似游戏 HUD 的截图。"""
    font = ImageFont.load_default(size=size)
    image = Image.new("RGB", (max(220, 30 * len(text)), 96), background)
    draw = ImageDraw.Draw(image)
    draw.text((14, 18), text, fill=foreground, font=font)
    return image


class _StubEngine(OcrEngine):
    """测试替身：验证 pipeline 的流程编排（不做真实识别）。"""

    key = "stub"
    label = "测试桩"
    needs_preprocess = False

    def __init__(self, text: str) -> None:
        self.text = text

    def available(self) -> bool:
        return True

    def recognize(self, image) -> str:
        return self.text


def test_preprocess_produces_binary_and_scale() -> None:
    image = render_text("8888", size=20)
    binary = prepare_for_ocr(image, PreprocessOptions(scale=3, min_height=96))
    assert binary.mode == "L"
    assert binary.height >= 96 * 1  # 已按比例放大
    colors = set(binary.getdata())
    assert colors <= {0, 255}
    # 深色背景应自动反相成白底黑字：四角为白色
    assert binary.getpixel((1, 1)) == 255


def test_glyph_engine_recognizes_synthetic_hud() -> None:
    engine = GlyphTemplateEngine()
    assert engine.available()

    image = render_text("12345")
    assert engine.recognize(image) == "12345"

    readout = read_number(image, engine)
    assert readout.ok
    assert readout.value == 12345

    with_commas = render_text("1,234,567", size=44)
    readout = read_number(with_commas, engine)
    assert readout.ok
    assert readout.value == 1234567


def test_glyph_engine_reads_float() -> None:
    image = render_text("88.5")
    readout = read_number(image, GlyphTemplateEngine(), prefer_float=True)
    assert readout.ok
    assert readout.value == pytest.approx(88.5)


def test_pipeline_with_stub_engine_parses_prefix_suffix() -> None:
    image = render_text("1")
    readout = read_number(image, _StubEngine("金币: 1,234 个"))
    assert readout.ok
    assert readout.value == 1234
    assert readout.parse.had_separator


def test_pipeline_reports_failure() -> None:
    image = render_text("1")
    readout = read_number(image, _StubEngine("无法识别"))
    assert not readout.ok
    assert readout.value is None
    assert "未找到数字" in "".join(readout.parse.notes)


def test_pipeline_with_disabled_engine_raises() -> None:
    class _Unavailable(OcrEngine):
        key = "unavailable"
        label = "不可用"

        def available(self) -> bool:
            return False

        def recognize(self, image) -> str:  # pragma: no cover
            return "1"

    with pytest.raises(RuntimeError):
        read_number(render_text("1"), _Unavailable())


def test_ocr_value_then_scan_finds_address(backend) -> None:
    """端到端：从合成截图识别 4321，然后在模拟内存里定位同一个值。"""
    from game_modder.core.scanner import Scanner

    backend.plant_value(0x10008000, 4321, ValueType.INT32)
    image = render_text("4,321")
    readout = read_number(image, GlyphTemplateEngine())
    assert readout.ok
    assert readout.value == 4321

    scanner = Scanner(backend, ValueType.INT32)
    results = scanner.first_scan(readout.value)
    assert [item.address for item in results] == [0x10008000]


@pytest.mark.skipif(not TesseractEngine().available(), reason="本机未安装 tesseract")
def test_tesseract_on_synthetic_image() -> None:
    image = render_text("1,234", size=60)
    readout = read_number(image, TesseractEngine())
    assert readout.ok
    assert readout.value == 1234
