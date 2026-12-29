"""Read printed text from a photo or scanned page, on this computer.

RapidOCR ships its models with the package, so nothing is sent anywhere. Tesseract is used
instead where RapidOCR is not installed.
"""
import io
import logging
import threading
from functools import lru_cache

from PIL import Image, ImageOps

log = logging.getLogger(__name__)
_lock = threading.Lock()

# (left, top, bottom, text, score) of one piece of recognised text.
Piece = tuple[float, float, float, str, float]


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import RapidOCR

    engine = RapidOCR()
    logging.getLogger("RapidOCR").setLevel(logging.WARNING)
    return engine


def _recognise(image: Image.Image, flip_lines: bool) -> tuple[list[Piece], bool]:
    """The pieces found, and whether most of them stand on end (the picture is sideways)."""
    with _lock:  # one model instance, used by the worker and by requests
        result = _engine()(image, use_cls=flip_lines)
    if result.boxes is None:
        return [], False
    pieces = [(float(box[:, 0].min()), float(box[:, 1].min()), float(box[:, 1].max()), text.strip(), float(score))
              for box, text, score in zip(result.boxes, result.txts, result.scores)]
    upright = [(box[:, 1].max() - box[:, 1].min(), box[:, 0].max() - box[:, 0].min()) for box in result.boxes]
    return pieces, 2 * sum(height > width for height, width in upright) > len(pieces)


def _certainty(pieces: list[Piece]) -> float:
    return sum(len(text) * score for *_, text, score in pieces)


def _rapid(image: Image.Image) -> list[Piece]:
    pieces, sideways = _recognise(image, flip_lines=True)
    if not sideways:
        return pieces
    # Turn both ways. Upside-down lines are not flipped here, so only the right turn reads well.
    turns = [_recognise(image.rotate(angle, expand=True), flip_lines=False)[0] for angle in (90, 270)]
    return max(turns, key=_certainty)


def _tesseract(image: Image.Image) -> list[Piece]:
    import pytesseract

    data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
    return [(data["left"][i], data["top"][i], data["top"][i] + data["height"][i], word.strip(),
             max(float(data["conf"][i]), 0) / 100)
            for i, word in enumerate(data["text"]) if word.strip()]


def rows(pieces: list[Piece]) -> list[tuple[str, float]]:
    """Join pieces that sit on one line, so a label and its value are read together.

    Each row scores as its weakest piece.
    """
    grouped: list[list[Piece]] = []
    for piece in sorted(pieces, key=lambda p: (p[1] + p[2]) / 2):
        middle = (piece[1] + piece[2]) / 2
        if grouped and grouped[-1][0][1] <= middle <= grouped[-1][0][2]:
            grouped[-1].append(piece)
        else:
            grouped.append([piece])
    return [(" ".join(p[3] for p in sorted(row, key=lambda p: p[0])), min(p[4] for p in row))
            for row in grouped]


def read(image_bytes: bytes) -> list[tuple[str, float]]:
    """(line, score) from top to bottom; empty when nothing can be read."""
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(image_bytes))).convert("RGB")
        try:
            return rows(_rapid(image))
        except ImportError:
            return rows(_tesseract(image))
    except Exception as error:  # a file that cannot be read goes to a person, not to a failure
        log.warning("Text recognition unavailable or failed: %s", type(error).__name__)
        return []
