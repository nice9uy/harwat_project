import io
import logging
from contextlib import contextmanager
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import FileField
from PIL import Image, ImageOps

MAX_SIDE = 1600
JPEG_QUALITY = 75
NAMA_MAKS = 50

log = logging.getLogger(__name__)


def compress_photo(upload):
    """Shrink an uploaded photo to at most MAX_SIDE px and re-encode as JPEG.

    Phone photos are often 3-10 MB; this typically brings them to a few
    hundred KB. EXIF orientation is applied first so portrait shots stay
    upright once the metadata is dropped.
    """
    upload.seek(0)
    with Image.open(upload) as img:
        img = ImageOps.exif_transpose(img)
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        if img.mode != "RGB":
            background = Image.new("RGB", img.size, "white")
            rgba = img.convert("RGBA")
            background.paste(rgba, mask=rgba.getchannel("A"))
            img = background
        out = io.BytesIO()
        # Not progressive: encoding takes twice as long for ~2% smaller files,
        # and many photos arrive at once (an inspection has up to 4 per part).
        img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    # A short name: phone and download file names can run past the 100
    # characters a photo column holds.
    return ContentFile(out.getvalue(), name=f"{Path(upload.name).stem[:NAMA_MAKS]}.jpg")


def foto_bersih(foto):
    """For a form's clean step: a newly uploaded photo shrunk, or a form error
    when it was cut short on its way (Django's ImageField only looks at the
    start of the file). Anything else (the stored photo, none) stays as it is."""
    if not isinstance(foto, UploadedFile):
        return foto
    try:
        return compress_photo(foto)
    except (OSError, SyntaxError, ValueError):  # what Pillow raises on broken files
        raise ValidationError(f"Foto {foto.name} rusak atau tidak bisa dibaca. Pilih foto lain.") from None


def berkas(objek):
    """The files (photos) of model instances."""
    return [
        getattr(o, f.name) for o in objek for f in o._meta.fields
        if isinstance(f, FileField) and getattr(o, f.name)
    ]


@contextmanager
def simpan_utuh():
    """transaction.atomic() for rows with photos: when the block fails, the
    files its rows already put in storage go too (a rollback only takes the
    rows back). Yields a list; append each new row to it before its save()."""
    baru, gagal = [], False
    try:
        with transaction.atomic():
            try:
                yield baru
            except BaseException:
                # Only what fails in here: after an error on the commit itself
                # the rows may be there after all, and need their photos.
                gagal = True
                raise
    finally:
        if gagal:
            for f in berkas(baru):
                if f._committed:  # in storage, not just assigned
                    try:
                        f.storage.delete(f.name)
                    except Exception:  # the error that brought us here matters more
                        log.exception("Foto %s dari simpan yang gagal tidak terhapus", f.name)
