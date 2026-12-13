"""Screen capture (grim), area selection (slurp) and text recognition (tesseract)."""

import io
import logging
import re
import subprocess
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from . import hypr

log = logging.getLogger(__name__)

# Tesseract language codes for the two sides of a translation.
OCR_LANG = {"DE": "deu", "EN": "eng"}

_SLURP_STYLE = ["-b", "#00000055", "-c", "#4fc3f7ff", "-s", "#4fc3f718", "-w", "2"]


class CaptureError(Exception):
    """A step failed in a way the user should see."""


@dataclass
class Screenshot:
    image: Image.Image
    origin_x: float  # layout coordinates of the image's top-left corner
    origin_y: float
    scale: float  # image pixels per layout pixel


def _run(cmd: list[str], timeout: float, input_data: bytes | None = None
         ) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(cmd, capture_output=True, input=input_data, timeout=timeout)
    except FileNotFoundError as exc:
        raise CaptureError(f"'{cmd[0]}' is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise CaptureError(f"'{cmd[0]}' took too long") from exc


def _layout_bounds() -> tuple[float, float, float, float] | None:
    """Bounding box of all monitors in layout (logical) coordinates."""
    boxes: list[tuple[float, float, float, float]] = []
    for mon in hypr.monitors():
        try:
            scale = float(mon.get("scale") or 1)
            width, height = mon["width"] / scale, mon["height"] / scale
            if mon.get("transform", 0) % 2 == 1:  # rotated 90/270 degrees
                width, height = height, width
            boxes.append((mon["x"], mon["y"], mon["x"] + width, mon["y"] + height))
        except (KeyError, TypeError, ZeroDivisionError):
            continue
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def grab_screen() -> Screenshot:
    """Capture every monitor now, before the selection overlay appears.

    Taking the picture first means neither the popup nor slurp's dimmed
    overlay (which Hyprland fades out with an animation) ends up in it, and
    short-lived text such as tooltips is kept.
    """
    proc = _run(["grim", "-t", "ppm", "-"], timeout=10)
    if proc.returncode != 0:
        raise CaptureError(f"Screenshot failed: {proc.stderr.decode(errors='replace').strip()}")
    image = Image.open(io.BytesIO(proc.stdout))
    image.load()

    bounds = _layout_bounds()
    if bounds is None:
        return Screenshot(image, 0, 0, 1.0)
    left, top, right, _ = bounds
    return Screenshot(image, left, top, image.width / (right - left))


def select_region() -> tuple[int, int, int, int] | None:
    """Let the user drag a rectangle. None if they pressed Escape."""
    proc = _run(["slurp", "-f", "%x %y %w %h", *_SLURP_STYLE], timeout=600)
    if proc.returncode != 0:
        return None
    try:
        x, y, w, h = (int(v) for v in proc.stdout.split())
    except ValueError:
        return None
    if w < 4 or h < 4:
        return None
    return x, y, w, h


def crop(shot: Screenshot, region: tuple[int, int, int, int]) -> Image.Image:
    x, y, w, h = region
    s = shot.scale
    box = (
        round((x - shot.origin_x) * s),
        round((y - shot.origin_y) * s),
        round((x - shot.origin_x + w) * s),
        round((y - shot.origin_y + h) * s),
    )
    return shot.image.crop(box)


def _percentile(gray: Image.Image, fraction: float) -> int:
    histogram = gray.histogram()
    wanted = fraction * sum(histogram)
    seen = 0
    for level, count in enumerate(histogram):
        seen += count
        if seen >= wanted:
            return level
    return 255


def preprocess(image: Image.Image, scale: int) -> Image.Image:
    """Turn a game screenshot into enlarged dark text on a light background."""
    rgb = image.convert("RGB")
    gray = rgb.convert("L")
    light_text = ImageStat.Stat(gray).mean[0] < 110
    if light_text:
        # Light, often coloured text on a dark background (chat, tooltips).
        # Taking each pixel's strongest colour channel makes every text
        # colour bright.
        r, g, b = rgb.split()
        gray = ImageChops.lighter(ImageChops.lighter(r, g), b)
    if scale > 1:
        gray = gray.resize((gray.width * scale, gray.height * scale), Image.Resampling.LANCZOS)

    if not light_text:
        return ImageOps.expand(ImageOps.autocontrast(gray, cutoff=1), border=24, fill=255)

    # Keep only the bright text: cut halfway between the background (most
    # pixels) and the text (the brightest few). Game fonts have a dark
    # outline; simply inverting would turn it into a white halo that runs
    # the letters together.
    background, text = _percentile(gray, 0.5), _percentile(gray, 0.99)
    if text - background > 40:
        cut = (background + text) / 2
        gray = gray.point([0 if v > cut else 255 for v in range(256)])  # lookup table for mode "L"
        gray = gray.filter(ImageFilter.GaussianBlur(scale / 3))  # smooth the jagged edges
    else:
        gray = ImageOps.invert(gray)
    # A light frame stops tesseract from missing text that touches the edge.
    return ImageOps.expand(gray, border=24, fill=255)


def recognize(image: Image.Image, lang: str, scale: int = 3, psm: int = 6,
              tessdata_dir: str = "") -> str:
    """OCR the image and return cleaned-up text."""
    buf = io.BytesIO()
    preprocess(image, scale).save(buf, format="PNG")

    cmd = ["tesseract", "stdin", "stdout", "-l", lang, "--psm", str(psm)]
    if tessdata_dir:
        cmd += ["--tessdata-dir", tessdata_dir]
    proc = _run(cmd, timeout=60, input_data=buf.getvalue())
    stderr = proc.stderr.decode(errors="replace")
    if proc.returncode != 0 or "Failed loading language" in stderr:
        if "Failed loading language" in stderr or "Error opening data file" in stderr:
            package = {"deu": "tesseract-data-deu", "eng": "tesseract-data-eng"}.get(lang, lang)
            raise CaptureError(f"OCR language '{lang}' is missing. Install it: "
                               f"sudo pacman -S {package}")
        raise CaptureError(f"OCR failed: {stderr.strip()[:300]}")
    return clean_text(proc.stdout.decode(errors="replace"))


# A new line that starts like this is a new chat message, not a continuation.
_NEW_ENTRY = re.compile(r"^(\[|\(|\d{1,2}:\d{2}|[-•*] )")
_SENTENCE_END = (".", "!", "?", ":", "\"", "“", "”", "»", "«")


def clean_text(raw: str) -> str:
    """Join wrapped lines back into paragraphs so they translate as sentences."""
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    longest = max((len(line) for line in lines), default=0)

    paragraphs: list[str] = []
    current: list[str] = []
    previous = ""

    def flush() -> None:
        if current:
            paragraphs.append(" ".join(current))
            current.clear()

    for line in lines:
        if not line:
            flush()
            previous = ""
            continue
        if sum(ch.isalnum() for ch in line) < 2:  # OCR noise from borders/icons
            continue
        if current and _NEW_ENTRY.match(line):
            flush()
        elif current and previous.endswith(_SENTENCE_END) and len(previous) < 0.6 * longest:
            flush()  # short line ending a sentence: end of a paragraph

        if current and current[-1].endswith("-") and len(current[-1]) > 1 and current[-1][-2].isalpha():
            # A word split across lines: "Abenteu-" + "rer" -> "Abenteurer",
            # but keep the hyphen in compounds like "Nord-" + "Süd".
            if line[0].islower():
                current[-1] = current[-1][:-1] + line
            else:
                current[-1] = current[-1] + line
        else:
            current.append(line)
        previous = line
    flush()
    return "\n".join(paragraphs)
