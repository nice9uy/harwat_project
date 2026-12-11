"""Log Error: unhandled exceptions of requests, stored for the superuser menu.

Django logs every exception a view lets through (the 500 page) on the
``django.request`` logger with the request and ``exc_info``; PencatatError,
wired to that logger in settings.LOGGING, stores each one as a LogError row.
Responses logged as 5xx without an exception (a 503 on purpose) are skipped.
"""
import asyncio
import datetime
import ipaddress
import logging
import threading
import traceback as tb

from django.db import close_old_connections, connection, transaction
from django.utils import timezone

SIMPAN_HARI = 90
SIMPAN_MAKS = 5000  # at most this many rows: an error anyone can trigger must not fill the table
BERSIHKAN_SETIAP = 50  # every 50th stored error drops the ones older than SIMPAN_HARI, and beyond SIMPAN_MAKS

_hitung = 0
_sedang = threading.local()


class PencatatError(logging.Handler):
    def emit(self, record):
        if not record.exc_info or getattr(_sedang, "aktif", False):
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:  # sync code (a sync view's thread): store here
            _simpan(record)
        else:
            # On the event loop the ORM refuses to run: store from a thread.
            threading.Thread(target=_simpan_di_thread, args=(record,), daemon=True).start()


def _simpan_di_thread(record):
    try:
        _simpan(record)
    finally:
        close_old_connections()


def _simpan(record):
    global _hitung
    _sedang.aktif = True  # an error while storing must not be stored again
    # Under ASGI Django makes the 500 page in a worker thread of its own,
    # where no request ever closes the connection opened here: close it
    # again (not one that was already in use, nor inside a transaction).
    dibuka = connection.connection is None
    try:
        from .batas_login import ip_klien
        from .models import LogError

        jenis, nilai, jejak = record.exc_info
        request = getattr(record, "request", None)
        user = getattr(request, "user", None) if request is not None else None
        with transaction.atomic():  # a failed insert must not break an outer transaction
            LogError.objects.create(
                jenis=getattr(jenis, "__qualname__", str(jenis))[:200],
                pesan=str(nilai)[:2000],
                traceback="".join(tb.format_exception(jenis, nilai, jejak))[-20000:],
                metode=(getattr(request, "method", "") or "")[:10],
                path=request.get_full_path()[:500] if request is not None else "",
                ip=_ip(ip_klien(request)) if request is not None else None,
                user_id=user.pk if getattr(user, "is_authenticated", False) else None,
            )
        _hitung += 1
        if _hitung % BERSIHKAN_SETIAP == 0:
            LogError.objects.filter(waktu__lt=timezone.now() - datetime.timedelta(days=SIMPAN_HARI)).delete()
            tepi = LogError.objects.order_by("-id").values_list("id", flat=True)[SIMPAN_MAKS - 1:SIMPAN_MAKS].first()
            if tepi is not None:
                LogError.objects.filter(id__lt=tepi).delete()
    except Exception:  # never turn a 500 into a crash of the logging itself
        pass
    finally:
        _sedang.aktif = False
        if dibuka and not connection.in_atomic_block:
            connection.close()


def _ip(teks):
    """The address if it is one (X-Real-IP is a header: it may hold anything)."""
    try:
        return str(ipaddress.ip_address(teks))
    except ValueError:
        return None
