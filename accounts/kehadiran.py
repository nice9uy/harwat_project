"""Who is online: the signed-in users who opened a page in the last
ONLINE_MENIT minutes, shown on the Server page.

KehadiranMiddleware notes the time of a signed-in user's request in
KehadiranPengguna. To keep that off the database's back, each app process
writes a user's row at most once every JEDA_TULIS seconds (a user who is
counted stays counted: ONLINE_MENIT is much longer than JEDA_TULIS). The rows
live in the database, so the three app replicas share one count. Logging out
removes the row: that user is offline at once; logging in writes it at once.
"""
import datetime
import logging
import time

from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver
from django.utils import timezone

from .models import KehadiranPengguna, User

ONLINE_MENIT = 5
JEDA_TULIS = 60

log = logging.getLogger(__name__)

# user id -> time.monotonic() of this process's last write of their row.
_ditulis: dict[int, float] = {}


def catat(user, paksa=False):
    """Note that ``user`` is active now (unless this process did so less than
    JEDA_TULIS seconds ago). Never raises: a missed note must not break the
    page being served."""
    kini = time.monotonic()
    if not paksa and kini - _ditulis.get(user.pk, float("-inf")) < JEDA_TULIS:
        return
    try:
        KehadiranPengguna.objects.bulk_create(
            [KehadiranPengguna(user_id=user.pk, terakhir=timezone.now())],
            update_conflicts=True,
            unique_fields=["user"],
            update_fields=["terakhir"],
        )
    except Exception:
        log.warning("kehadiran: waktu aktif user %s tidak tercatat", user.pk, exc_info=True)
        return
    _ditulis[user.pk] = kini


def hapus(user):
    _ditulis.pop(user.pk, None)
    KehadiranPengguna.objects.filter(user_id=user.pk).delete()


def ringkasan():
    """How many active accounts are online now, out of how many there are."""
    batas = timezone.now() - datetime.timedelta(minutes=ONLINE_MENIT)
    online = KehadiranPengguna.objects.filter(terakhir__gte=batas, user__is_active=True).count()
    total = User.objects.filter(is_active=True).count()
    return {
        "online": online,
        "total": total,
        "persen": round(online * 100 / total, 1) if total else 0,
        "menit": ONLINE_MENIT,
    }


@receiver(user_logged_in)
def _masuk(sender, request, user, **kwargs):
    catat(user, paksa=True)


@receiver(user_logged_out)
def _keluar(sender, request, user, **kwargs):
    if user is not None:
        hapus(user)


class KehadiranMiddleware:
    """Notes each signed-in user's request (after the response is made, so the
    page is never held up by it)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            catat(user)
        return response
