"""截图预处理：放大、灰度、对比度增强、二值化。

针对游戏画面里的小号数字：先裁切（由 UI 完成），再放大 2~4 倍并二值化，
能显著提升 tesseract / Windows OCR 的识别率。
"""

from __future__ import annotations

from dataclasses import dataclass

try:  # Pillow 在 requirements 中，测试环境也应安装
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - 缺少 Pillow 时给出明确错误
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]


@dataclass
class PreprocessOptions:
    scale: int = 3
    min_height: int = 96
    threshold: int = 150
    invert: bool = False
    auto_invert: bool = True
    padding: int = 8


def require_pillow() -> None:
    if Image is None:
        raise RuntimeError("缺少 Pillow，请先执行 pip install pillow")


def _binarize(gray, threshold: int):
    return gray.point(lambda value: 255 if value >= threshold else 0, mode="L")


def prepare_for_ocr(image, options: PreprocessOptions | None = None):
    """返回适合 OCR 的黑字白底图像。"""
    require_pillow()
    opts = options or PreprocessOptions()
    if image.mode != "RGB":
        image = image.convert("RGB")

    # 放大：优先保证高度达到 min_height
    width, height = image.size
    if height <= 0 or width <= 0:
        raise ValueError("截图区域为空")
    scale = max(1, int(opts.scale))
    if height * scale < opts.min_height:
        scale = max(scale, (opts.min_height + height - 1) // height)
    if scale > 1:
        image = image.resize((width * scale, height * scale), Image.LANCZOS)

    gray = ImageOps.grayscale(image)
    gray = ImageOps.autocontrast(gray)

    # 判断背景深浅：边缘像素均值更接近背景
    background_dark = _is_dark_background(gray)
    use_invert = opts.invert or (opts.auto_invert and background_dark)
    if use_invert:
        gray = ImageOps.invert(gray)

    binary = _binarize(gray, opts.threshold)
    if opts.padding:
        binary = ImageOps.expand(binary, border=opts.padding, fill=255)
    return binary


def _is_dark_background(gray) -> bool:
    width, height = gray.size
    pixels = gray.load()
    samples = []
    step_x = max(1, width // 16)
    step_y = max(1, height // 8)
    for x in range(0, width, step_x):
        samples.append(pixels[x, 0])
        samples.append(pixels[x, height - 1])
    for y in range(0, height, step_y):
        samples.append(pixels[0, y])
        samples.append(pixels[width - 1, y])
    if not samples:
        return False
    average = sum(samples) / len(samples)
    return average < 110
