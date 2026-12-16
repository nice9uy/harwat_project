"""Who is online: the signed-in users who opened a page in the last
ONLINE_MENIT minutes, shown on the Server page.

KehadiranMiddleware notes when a signed-in user's request began in
KehadiranPengguna.terakhir. To keep that off the database's back, each app
process writes a user's row at most once every JEDA_TULIS seconds (a user who
is counted stays counted: ONLINE_MENIT is much longer than JEDA_TULIS). The
rows live in the database, so the app replicas share one count.

Logging out stamps KehadiranPengguna.keluar, and only activity that began
after it counts. A request that was already under way when the user logged
out (the Server page refreshes itself every second) finishes afterwards and
notes its start time, which is before the logout: it no longer brings the
user back online for five minutes. Logging in notes the user at once.
"""
import datetime
import logging
import time

from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.db.models import F, Q
from django.dispatch import receiver
from django.utils import timezone

from .models import KehadiranPengguna, User

ONLINE_MENIT = 5
JEDA_TULIS = 60

log = logging.getLogger(__name__)

# user id -> time.monotonic() of this process's last write of their row.
_ditulis: dict[int, float] = {}


def catat(user, waktu=None, paksa=False):
    """Note that ``user`` was active at ``waktu`` (when their request began;
    now by default), unless this process did so less than JEDA_TULIS seconds
    ago. The time only moves forward: a slow request finishing late does not
    set it back. Never raises: a missed note must not break the page."""
    kini = time.monotonic()
    if not paksa and kini - _ditulis.get(user.pk, float("-inf")) < JEDA_TULIS:
        return
    waktu = waktu or timezone.now()
    try:
        diubah = KehadiranPengguna.objects.filter(user_id=user.pk, terakhir__lt=waktu).update(terakhir=waktu)
        if not diubah:
            # No row yet (or one already later than ``waktu``, which this leaves alone).
            KehadiranPengguna.objects.bulk_create(
                [KehadiranPengguna(user_id=user.pk, terakhir=waktu)], ignore_conflicts=True,
            )
    except Exception:
        log.warning("kehadiran: waktu aktif user %s tidak tercatat", user.pk, exc_info=True)
        return
    _ditulis[user.pk] = kini


def keluar(user):
    """``user`` logged out: offline from now until activity that began later."""
    _ditulis.pop(user.pk, None)
    kini = timezone.now()
    KehadiranPengguna.objects.bulk_create(
        [KehadiranPengguna(user_id=user.pk, terakhir=kini, keluar=kini)],
        update_conflicts=True,
        unique_fields=["user"],
        update_fields=["keluar"],
    )


def ringkasan():
    """How many active accounts are online now, out of how many there are."""
    batas = timezone.now() - datetime.timedelta(minutes=ONLINE_MENIT)
    online = (
        KehadiranPengguna.objects.filter(terakhir__gte=batas, user__is_active=True)
        .filter(Q(keluar__isnull=True) | Q(terakhir__gt=F("keluar")))
        .count()
    )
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
        keluar(user)


class KehadiranMiddleware:
    """Notes each signed-in request by the time it began (written after the
    response is made, so the page is never held up by it)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        mulai = timezone.now()
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            catat(user, waktu=mulai)
        return response
