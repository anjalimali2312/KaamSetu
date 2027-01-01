"""Get plain text (and page images for scanned PDFs) out of an uploaded tender or photo."""
import io
import os

from pypdf import PdfReader

MIN_CHARS_PER_PAGE = 40
MAX_RENDER_PAGES = 10
MAX_IMAGE_SIDE = 1600

MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".heic": "image/heic",
}


def guess_image_mime(filename: str, fallback: str = "image/jpeg") -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    return MIME_BY_EXT.get(ext, fallback)


def _to_jpeg_bytes(raw: bytes, max_side: int = MAX_IMAGE_SIDE):
    """Normalize arbitrary image bytes to JPEG (resizing oversized scans for vision APIs)."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img = img.convert("RGB")
            w, h = img.size
            if max(w, h) > max_side:
                scale = max_side / float(max(w, h))
                img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=85)
            return out.getvalue()
    except Exception:
        return None


def _render_with_pypdfium2(raw: bytes, page_indices=None, max_pages: int = MAX_RENDER_PAGES):
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return []
    images = []
    doc = pdfium.PdfDocument(raw)
    try:
        indices = list(page_indices) if page_indices is not None else list(range(len(doc)))
        for i in indices[:max_pages]:
            if i >= len(doc):
                continue
            page = doc[i]
            bitmap = page.render(scale=2.0)
            pil_img = bitmap.to_pil().convert("RGB")
            buf = io.BytesIO()
            pil_img.save(buf, format="JPEG", quality=85)
            images.append(("image/jpeg", buf.getvalue()))
    finally:
        doc.close()
    return images


def _render_with_fitz(raw: bytes, page_indices=None, max_pages: int = MAX_RENDER_PAGES):
    try:
        import fitz
    except ImportError:
        return []
    images = []
    doc = fitz.open(stream=raw, filetype="pdf")
    try:
        indices = list(page_indices) if page_indices is not None else list(range(len(doc)))
        for i in indices[:max_pages]:
            if i >= len(doc):
                continue
            pix = doc[i].get_pixmap(dpi=150)
            jpg = _to_jpeg_bytes(pix.tobytes("png")) or pix.tobytes("png")
            mime = "image/jpeg" if jpg[:2] == b"\xff\xd8" else "image/png"
            images.append((mime, jpg))
    finally:
        doc.close()
    return images


def _extract_embedded_images(reader: PdfReader, page_indices=None, max_pages: int = MAX_RENDER_PAGES):
    """Extract embedded scan images from selected PDF pages using pypdf + Pillow."""
    images = []
    indices = list(page_indices) if page_indices is not None else list(range(len(reader.pages)))
    for i in indices[:max_pages]:
        if i >= len(reader.pages):
            continue
        page = reader.pages[i]
        page_imgs = []
        try:
            items = list(page.images)
        except Exception:
            items = []
        for img_file in items:
            data = getattr(img_file, "data", None)
            if not data:
                continue
            converted = _to_jpeg_bytes(data)
            if converted:
                page_imgs.append(("image/jpeg", converted))
            else:
                mime = guess_image_mime(getattr(img_file, "name", ""), "image/png")
                page_imgs.append((mime, data))
        if page_imgs:
            # Prefer the largest image on a page (usually the full-page scan)
            page_imgs.sort(key=lambda pair: len(pair[1]), reverse=True)
            images.append(page_imgs[0])
    return images


def extract_pdf_images(raw: bytes, page_indices=None, max_pages: int = MAX_RENDER_PAGES) -> list:
    """Return a list of (mime_type, bytes) page images for a PDF."""
    for renderer in (_render_with_pypdfium2, _render_with_fitz):
        imgs = renderer(raw, page_indices=page_indices, max_pages=max_pages)
        if imgs:
            return imgs
    reader = PdfReader(io.BytesIO(raw))
    return _extract_embedded_images(reader, page_indices=page_indices, max_pages=max_pages)


def extract_document(filename: str, raw: bytes) -> dict:
    """Extract text and detect whether a PDF is scanned (image-only / very little text layer).

    Returns:
        {
          "text": str,
          "pages": list[str],
          "page_count": int,
          "is_scanned": bool,
          "page_images": list[(mime_type, bytes)],
        }
    """
    name = (filename or "").lower()
    if not name.endswith(".pdf"):
        text = raw.decode("utf-8", errors="ignore").strip()
        return {
            "text": text,
            "pages": [text] if text else [],
            "page_count": 1 if text else 0,
            "is_scanned": False,
            "page_images": [],
        }

    reader = PdfReader(io.BytesIO(raw))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    page_count = len(pages)
    text = "\n\n".join(p for p in pages if p).strip()
    total_non_ws = len("".join(text.split()))
    threshold = max(MIN_CHARS_PER_PAGE, page_count * MIN_CHARS_PER_PAGE)
    is_scanned = page_count > 0 and total_non_ws < threshold
    empty_indices = [i for i, p in enumerate(pages) if len("".join(p.split())) < 20]
    page_images = []
    if is_scanned:
        page_images = extract_pdf_images(raw, max_pages=MAX_RENDER_PAGES)
    elif empty_indices:
        page_images = extract_pdf_images(raw, page_indices=empty_indices, max_pages=MAX_RENDER_PAGES)
    return {
        "text": text,
        "pages": pages,
        "page_count": page_count,
        "is_scanned": is_scanned,
        "page_images": page_images,
    }


def extract_text(filename: str, raw: bytes) -> str:
    """Backwards-compatible plain text extractor."""
    return extract_document(filename, raw)["text"]
