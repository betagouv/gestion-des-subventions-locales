"""
QR code utilities for the signed-document round-trip POC.

A small QR code is rendered at the bottom-left of every page of generated
documents (arrêté, lettre de notification). It encodes enough information
to reattach a scanned signed document to the right EnveloppeProjet.

Payload format (alphanumeric-mode compatible, colon-separated):

    GSL2:<ds_number>:<annee>:<D|S>:<A|L|R>:<page>

Example: GSL2:123456:2026:D:A:1

`GSL2` is a single token combining the prefix and format version. The
format only uses characters allowed in QR alphanumeric mode (`0-9 A-Z`
plus `:`), which packs at 11 bits per 2 chars and keeps the QR sparse.
`annee` is the year of the EnveloppeProjet's enveloppe (its campagne), so
a projet programmed over several campagnes is told apart. Dotation is
encoded as `D` (DETR) or `S` (DSIL); document type by its `short_code`.

Documents generated before the year was added carry the legacy format
`GSL1:<ds_number>:<D|S>:<A|L|R>:<page>`, still decoded with `annee=None`.
"""

import base64
import io
import re
from dataclasses import dataclass
from typing import Iterator

import segno

from dn.sync.models import Dotation
from gsl.notification.models import GeneratedDocument

PAYLOAD_PREFIX = "GSL2"

# Scale used when rasterising pages for QR detection. Kept module-level so the
# texture-patch code in `mask` can render at the exact same resolution and
# reuse the bbox coordinates without rescaling.
RENDER_SCALE = 200 / 72

_ALLOWED_DOTATIONS = (Dotation.DETR, Dotation.DSIL)

_DOTATION_TO_CODE = {Dotation.DETR: "D", Dotation.DSIL: "S"}
_CODE_TO_DOTATION = {v: k for k, v in _DOTATION_TO_CODE.items()}

_CODE_TO_DOCUMENT_TYPE = {
    document_type.short_code: document_type for document_type in GeneratedDocument.Type
}

_DOTATION_CODES = "".join(_DOTATION_TO_CODE.values())
_DOCUMENT_TYPE_CODES = "".join(_CODE_TO_DOCUMENT_TYPE)

_PAYLOAD_RE = re.compile(
    r"^(?:GSL2:(?P<ds_number>\d+):(?P<annee>\d{4})"
    r"|GSL1:(?P<legacy_ds_number>\d+))"
    rf":(?P<dotation>[{_DOTATION_CODES}])"
    rf":(?P<document_type>[{_DOCUMENT_TYPE_CODES}])"
    r":(?P<page>\d+)$"
)


@dataclass(frozen=True)
class QrPayload:
    ds_number: int
    # None on a legacy (GSL1) payload, generated before the year was encoded.
    annee: int | None
    dotation: str
    document_type: str
    page: int


@dataclass(frozen=True)
class QrHit:
    """A successfully decoded GSL QR on a rendered page.

    `bbox` is the axis-aligned bounding box of the QR in image-pixel space
    (top-down), as `(x, y, width, height)`. Image dimensions are exposed so
    callers can map pixel coordinates back to PDF user space (which is
    bottom-up).
    """

    payload: QrPayload
    bbox: tuple[float, float, float, float]
    image_width_px: int
    image_height_px: int


def build_payload(
    ds_number: int, annee: int, dotation: str, document_type: str, page: int
) -> str:
    if dotation not in _ALLOWED_DOTATIONS:
        raise ValueError(f"Unknown dotation: {dotation!r}")
    if document_type not in GeneratedDocument.Type.values:
        raise ValueError(f"Unknown document_type: {document_type!r}")
    if page < 1:
        raise ValueError(f"page must be >= 1, got {page}")
    if not 1000 <= annee <= 9999:
        raise ValueError(f"annee must have 4 digits, got {annee}")
    short_code = GeneratedDocument.Type(document_type).short_code
    return (
        f"{PAYLOAD_PREFIX}:{ds_number}:{annee}"
        f":{_DOTATION_TO_CODE[dotation]}"
        f":{short_code}"
        f":{page}"
    )


def parse_payload(raw: str) -> QrPayload | None:
    """Return a QrPayload, or None if the string is not a valid GSL payload."""
    match = _PAYLOAD_RE.match(raw.strip())
    if match is None:
        return None
    annee = match["annee"]
    return QrPayload(
        ds_number=int(match["ds_number"] or match["legacy_ds_number"]),
        annee=int(annee) if annee is not None else None,
        dotation=_CODE_TO_DOTATION[match["dotation"]],
        document_type=_CODE_TO_DOCUMENT_TYPE[match["document_type"]],
        page=int(match["page"]),
    )


def iter_decoded_pages(pdf_bytes: bytes) -> Iterator[QrHit | None]:
    """Yield one `QrHit | None` per page, in source order.

    Each yield = one page rasterised + QR-scanned. The caller controls
    pacing (and can interleave its own events between pages).
    """
    import pypdfium2 as pdfium
    import zxingcpp

    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        for page in pdf:
            image = page.render(scale=RENDER_SCALE).to_pil()
            found: QrHit | None = None
            for r in zxingcpp.read_barcodes(image):
                payload = parse_payload(r.text)
                if payload is None:
                    continue
                found = QrHit(
                    payload=payload,
                    bbox=_axis_aligned_bbox(r.position),
                    image_width_px=image.width,
                    image_height_px=image.height,
                )
                break
            yield found
    finally:
        pdf.close()


def decode_per_page(pdf_bytes: bytes) -> list[QrHit | None]:
    """One entry per page (0-based index in the source PDF). None = no GSL QR found."""
    return list(iter_decoded_pages(pdf_bytes))


def _axis_aligned_bbox(position) -> tuple[float, float, float, float]:
    """Return `(x, y, width, height)` enclosing the four corners of a `zxingcpp.Position`."""
    corners = (
        position.top_left,
        position.top_right,
        position.bottom_left,
        position.bottom_right,
    )
    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)
    return (float(x_min), float(y_min), float(x_max - x_min), float(y_max - y_min))


def generate_qr_png_data_uri(payload: str, scale: int = 2, border: int = 1) -> str:
    """Return a base64 PNG data URI suitable for CSS `content: url(...)`."""
    qr = segno.make(payload, error="h")  # high error correction for print/scan
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=scale, border=border)
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"
