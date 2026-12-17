"""内置数字模板识别（实验性兜底引擎）。

原理：把截图二值化后做连通域分割，把每个字形缩放到 16x24 网格，与内置
数字模板做像素相似度匹配。模板用 Pillow 默认字体现场渲染，因此完全没有
外部 OCR 依赖，适合识别清晰、等宽、无干扰的数字。

它无法和 tesseract / Windows OCR 相比，只作为「没有安装 OCR 依赖」时的兜底，
同时让自动化测试可以在 Linux 上跑通完整 OCR 链路。
"""

from __future__ import annotations


from ..core.errors import OcrError
from .preprocess import PreprocessOptions, prepare_for_ocr, require_pillow

GLYPH_W = 16
GLYPH_H = 24
DIGITS = "0123456789"
MIN_SCORE = 0.45

_TEMPLATES: dict[str, list[int]] = {}


def _load_font(size: int):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _glyph_bits(image) -> list[int]:
    """把单个字形图缩放到 16x24，底部对齐居中，返回 0/1 列表。"""
    from PIL import Image

    if image.mode != "L":
        image = image.convert("L")
    bbox = image.point(lambda value: 255 if value < 128 else 0).getbbox()
    if not bbox:
        return [0] * (GLYPH_W * GLYPH_H)
    glyph = image.crop(bbox)
    width, height = glyph.size
    scale = min(GLYPH_W / max(1, width), GLYPH_H / max(1, height))
    new_w = max(1, min(GLYPH_W, int(round(width * scale))))
    new_h = max(1, min(GLYPH_H, int(round(height * scale))))
    glyph = glyph.resize((new_w, new_h), Image.LANCZOS)

    canvas = Image.new("L", (GLYPH_W, GLYPH_H), 255)
    left = (GLYPH_W - new_w) // 2
    top = GLYPH_H - new_h  # 底部对齐，保持数字基线一致
    canvas.paste(glyph, (left, top))
    pixels = canvas.load()
    return [1 if pixels[x, y] < 128 else 0 for y in range(GLYPH_H) for x in range(GLYPH_W)]


def _build_templates() -> dict[str, list[int]]:
    global _TEMPLATES
    if _TEMPLATES:
        return _TEMPLATES
    require_pillow()
    from PIL import Image, ImageDraw

    font = _load_font(64)
    for char in DIGITS + ".,":
        image = Image.new("L", (96, 96), 255)
        draw = ImageDraw.Draw(image)
        draw.text((12, 12), char, fill=0, font=font)
        _TEMPLATES[char] = _glyph_bits(image)
    return _TEMPLATES


def _similarity(a: list[int], b: list[int]) -> float:
    if not a or not b:
        return 0.0
    matches = sum(1 for left, right in zip(a, b) if left == right)
    return matches / len(a)


def _components(binary) -> list[tuple[int, int, int, int]]:
    """8 邻接连通域，返回 (left, top, right, bottom) 列表。"""
    width, height = binary.size
    pixels = binary.load()
    visited = bytearray(width * height)
    boxes: list[tuple[int, int, int, int]] = []
    for start_y in range(height):
        for start_x in range(width):
            index = start_y * width + start_x
            if visited[index] or pixels[start_x, start_y] >= 128:
                continue
            stack = [(start_x, start_y)]
            visited[index] = 1
            min_x = max_x = start_x
            min_y = max_y = start_y
            area = 0
            while stack:
                x, y = stack.pop()
                area += 1
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < width and 0 <= ny < height:
                            nindex = ny * width + nx
                            if not visited[nindex] and pixels[nx, ny] < 128:
                                visited[nindex] = 1
                                stack.append((nx, ny))
            if area >= 3:
                boxes.append((min_x, min_y, max_x + 1, max_y + 1))
    return boxes


def _merge_boxes(boxes: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    """把横向重叠且竖向距离很近的碎片合并成一个字形。"""
    merged = True
    boxes = list(boxes)
    while merged:
        merged = False
        result: list[tuple[int, int, int, int]] = []
        used = [False] * len(boxes)
        for i, first in enumerate(boxes):
            if used[i]:
                continue
            left, top, right, bottom = first
            used[i] = True
            changed = True
            while changed:
                changed = False
                for j, second in enumerate(boxes):
                    if used[j]:
                        continue
                    s_left, s_top, s_right, s_bottom = second
                    overlap = min(right, s_right) - max(left, s_left)
                    min_width = min(right - left, s_right - s_left)
                    if overlap <= 0 or min_width <= 0 or overlap / min_width < 0.5:
                        continue
                    gap = max(top, s_top) - min(bottom, s_bottom)
                    if gap > max(2, int(0.15 * max(bottom - top, s_bottom - s_top))):
                        continue
                    left = min(left, s_left)
                    top = min(top, s_top)
                    right = max(right, s_right)
                    bottom = max(bottom, s_bottom)
                    used[j] = True
                    changed = True
                    merged = True
            result.append((left, top, right, bottom))
        boxes = result
    return boxes


class GlyphTemplateEngine:
    """纯 Pillow 的简易数字识别。"""

    key = "glyph"
    label = "内置数字模板（实验性）"
    needs_preprocess = False

    def available(self) -> bool:
        try:
            import PIL  # noqa: F401
        except ImportError:
            return False
        return True

    def preprocess_options(self) -> PreprocessOptions:
        return PreprocessOptions(scale=2, min_height=64, threshold=150, padding=0)

    def prepare(self, image):
        if not self.available():
            raise OcrError("内置模板识别需要 Pillow")
        return prepare_for_ocr(image, self.preprocess_options())

    def recognize(self, image) -> str:
        """识别数字；无法确定的字形用 ``?`` 占位。"""
        require_pillow()
        templates = _build_templates()
        # 自己完成二值化，输入可以是原始截图
        binary = self.prepare(image)
        width, height = binary.size
        if width < 2 or height < 2:
            return ""
        # 限制尺寸，避免连通域遍历过慢
        if height > 160:
            ratio = 160 / height
            binary = binary.resize((max(1, int(width * ratio)), 160))
            width, height = binary.size

        boxes = _merge_boxes(_components(binary))
        if not boxes:
            return ""
        heights = sorted(box[3] - box[1] for box in boxes)
        max_height = heights[-1]
        boxes.sort(key=lambda box: box[0])

        digit_boxes = [box for box in boxes if (box[3] - box[1]) >= 0.55 * max_height]
        baseline = sorted(box[3] for box in digit_boxes)[len(digit_boxes) // 2] if digit_boxes else max_height

        chars: list[str] = []
        for left, top, right, bottom in boxes:
            glyph = binary.crop((left, top, right, bottom))
            glyph_height = bottom - top
            glyph_width = right - left
            if glyph_height < 0.55 * max_height and glyph_width < 0.7 * max_height:
                # 标点：落在基线上方是小数点，下方是逗号
                chars.append("." if bottom <= baseline + 1 else ",")
                continue
            bits = _glyph_bits(glyph)
            best_char = "?"
            best_score = 0.0
            for char in DIGITS:
                score = _similarity(templates[char], bits)
                if score > best_score:
                    best_char = char
                    best_score = score
            if best_score < MIN_SCORE:
                best_char = "?"
            chars.append(best_char)
        return "".join(chars)


def clear_template_cache() -> None:
    _TEMPLATES.clear()
