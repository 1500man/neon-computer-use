"""Adaptive screen capture, Set-of-Mark annotation, 0-1000 grid overlay, and diff hashing."""

from __future__ import annotations

import base64
import io
import os
import tempfile
from dataclasses import dataclass
from typing import Optional

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageGrab, ImageStat

from uia_bridge import UIElement
from win32_input import Rect, denormalize_point

QUALITY_PRESETS: dict[str, tuple[int, int]] = {
    "low": (768, 62),
    "medium": (1152, 74),
    "high": (1600, 86),
}

ROLE_COLORS: dict[str, tuple[int, int, int]] = {
    "Button": (37, 99, 235),       # Blue
    "SplitButton": (37, 99, 235),
    "Edit": (5, 150, 105),         # Emerald
    "Document": (5, 150, 105),
    "ComboBox": (13, 148, 136),    # Teal
    "TabItem": (217, 119, 6),      # Amber
    "MenuItem": (234, 88, 12),     # Orange
    "Hyperlink": (124, 58, 237),   # Violet
    "CheckBox": (219, 39, 119),    # Pink
    "RadioButton": (219, 39, 119),
    "ListItem": (79, 70, 229),     # Indigo
    "TreeItem": (79, 70, 229),
}


@dataclass
class CaptureResult:
    image_b64: Optional[str]
    mime_type: str
    width: int
    height: int
    bytes_size: int
    screen_changed: bool
    diff_score: float
    saved_path: Optional[str]
    crop_region_norm: Optional[list[int]]
    skipped_image: bool = False


class ScreenCapturer:
    """Captures Windows screen/window/regions with token-saving compression & diff detection."""

    def __init__(self, temp_dir: Optional[str] = None) -> None:
        self._temp_dir = temp_dir or os.path.join(tempfile.gettempdir(), "neon-computer-use")
        os.makedirs(self._temp_dir, exist_ok=True)
        self._last_thumb: Optional[Image.Image] = None

    def _compute_diff(self, img: Image.Image) -> tuple[bool, float]:
        thumb = img.convert("L").resize((48, 48), Image.Resampling.BILINEAR)
        if self._last_thumb is None:
            self._last_thumb = thumb
            return True, 1.0
        diff = ImageChops.difference(thumb, self._last_thumb)
        mean_val = ImageStat.Stat(diff).mean[0] / 255.0
        self._last_thumb = thumb
        return (mean_val >= 0.004), round(float(mean_val), 4)

    def grab_rect(self, rect: Rect) -> Image.Image:
        return ImageGrab.grab(bbox=rect.as_tuple(), all_screens=True).convert("RGB")

    def compute_screen_changed(self, scope_rect: Rect) -> tuple[bool, float]:
        """Lightweight change detection without encoding or sending any image tokens."""
        img = self.grab_rect(scope_rect)
        return self._compute_diff(img)

    def capture(
        self,
        scope_rect: Rect,
        quality: str = "medium",
        annotate_elements: Optional[list[UIElement]] = None,
        draw_grid: bool = False,
        region_norm: Optional[list[int]] = None,
        skip_if_unchanged: bool = False,
        save_to_disk: bool = False,
    ) -> CaptureResult:
        preset_key = quality.lower() if quality.lower() in QUALITY_PRESETS else "medium"
        max_dim, jpeg_quality = QUALITY_PRESETS[preset_key]

        capture_rect = scope_rect
        norm_bounds = (0, 0, 1000, 1000)
        valid_region: Optional[list[int]] = None

        if region_norm and len(region_norm) == 4:
            x1, y1, x2, y2 = [max(0, min(1000, int(v))) for v in region_norm]
            if x2 > x1 + 10 and y2 > y1 + 10:
                px1, py1 = denormalize_point(x1, y1, scope_rect)
                px2, py2 = denormalize_point(x2, y2, scope_rect)
                capture_rect = Rect(px1, py1, max(px1 + 10, px2), max(py1 + 10, py2))
                norm_bounds = (x1, y1, x2, y2)
                valid_region = [x1, y1, x2, y2]

        img = self.grab_rect(capture_rect)
        changed, diff_score = self._compute_diff(img)

        if skip_if_unchanged and not changed:
            return CaptureResult(
                image_b64=None,
                mime_type="image/jpeg",
                width=img.width,
                height=img.height,
                bytes_size=0,
                screen_changed=False,
                diff_score=diff_score,
                saved_path=None,
                crop_region_norm=valid_region,
                skipped_image=True,
            )

        # Downscale cleanly while preserving aspect ratio
        scale = min(1.0, max_dim / max(1, max(img.width, img.height)))
        if scale < 1.0:
            new_size = (max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale))))
            img = img.resize(new_size, Image.Resampling.LANCZOS)

        if draw_grid:
            self._draw_coordinate_grid(img, norm_bounds)

        if annotate_elements:
            self._draw_som_overlay(img, capture_rect, annotate_elements)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
        raw_bytes = buf.getvalue()

        saved_path: Optional[str] = None
        if save_to_disk:
            saved_path = os.path.join(self._temp_dir, "last_capture.jpg")
            try:
                with open(saved_path, "wb") as f:
                    f.write(raw_bytes)
            except OSError:
                saved_path = None

        return CaptureResult(
            image_b64=base64.b64encode(raw_bytes).decode("ascii"),
            mime_type="image/jpeg",
            width=img.width,
            height=img.height,
            bytes_size=len(raw_bytes),
            screen_changed=changed,
            diff_score=diff_score,
            saved_path=saved_path,
            crop_region_norm=valid_region,
            skipped_image=False,
        )

    def _draw_coordinate_grid(self, img: Image.Image, norm_bounds: tuple[int, int, int, int]) -> None:
        draw = ImageDraw.Draw(img, "RGBA")
        font = ImageFont.load_default()
        nx1, ny1, nx2, ny2 = norm_bounds
        span_x = max(1, nx2 - nx1)
        span_y = max(1, ny2 - ny1)
        step = 100 if max(span_x, span_y) > 400 else 50

        start_x = ((nx1 + step - 1) // step) * step
        for gx in range(start_x, nx2, step):
            px = int(round(((gx - nx1) / span_x) * img.width))
            draw.line([(px, 0), (px, img.height)], fill=(255, 64, 64, 95), width=1)
            draw.rectangle([px + 2, 2, px + 30, 14], fill=(0, 0, 0, 165))
            draw.text((px + 4, 3), str(gx), fill=(255, 255, 255, 235), font=font)

        start_y = ((ny1 + step - 1) // step) * step
        for gy in range(start_y, ny2, step):
            py = int(round(((gy - ny1) / span_y) * img.height))
            draw.line([(0, py), (img.width, py)], fill=(255, 64, 64, 95), width=1)
            draw.rectangle([2, py + 2, 30, py + 14], fill=(0, 0, 0, 165))
            draw.text((4, py + 3), str(gy), fill=(255, 255, 255, 235), font=font)

    def _draw_som_overlay(
        self,
        img: Image.Image,
        capture_rect: Rect,
        elements: list[UIElement],
    ) -> None:
        draw = ImageDraw.Draw(img, "RGBA")
        font = ImageFont.load_default()
        sx = img.width / max(1, capture_rect.width)
        sy = img.height / max(1, capture_rect.height)

        for el in elements:
            x1 = int(round((el.rect.left - capture_rect.left) * sx))
            y1 = int(round((el.rect.top - capture_rect.top) * sy))
            x2 = int(round((el.rect.right - capture_rect.left) * sx))
            y2 = int(round((el.rect.bottom - capture_rect.top) * sy))
            if x2 <= 0 or y2 <= 0 or x1 >= img.width or y1 >= img.height:
                continue
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(img.width - 1, x2), min(img.height - 1, y2)

            rgb = ROLE_COLORS.get(el.role, (220, 38, 38))
            draw.rectangle([x1, y1, x2, y2], outline=(*rgb, 210), width=2)

            tag = str(el.id)
            tw = 6 * len(tag) + 6
            th = 13
            tx = max(0, min(img.width - tw - 1, x1))
            ty = max(0, y1 - th if y1 >= th else y1)
            draw.rectangle([tx, ty, tx + tw, ty + th], fill=(*rgb, 230))
            draw.text((tx + 3, ty + 1), tag, fill=(255, 255, 255, 255), font=font)
