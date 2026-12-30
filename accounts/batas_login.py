"""Login throttling for the web login page.

After BATAS_USERNAME failed attempts on one username, or BATAS_IP from one
client IP, within JENDELA, that username or IP is refused for KUNCI. Each attempt is
counted before its password is checked (mulai_percobaan), so attempts sent
all at once can't slip past the limit. A successful login clears the
username's count.
"""
import datetime
import os

from django.db import transaction
from django.utils import timezone

from .models import GagalLogin

BATAS_USERNAME = 7
# BATAS_LOGIN_IP in the environment (.env.prod) raises it where many users
# reach the server from one address: a router that rewrites the source
# address of traffic between subnets makes all of them one client here.
BATAS_IP = int(os.environ.get("BATAS_LOGIN_IP", "") or 30)
JENDELA = datetime.timedelta(minutes=15)
KUNCI = datetime.timedelta(minutes=15)


def ip_klien(request):
    """The client's address: nginx's X-Real-IP (it sets the header itself,
    overwriting whatever the client sent), else the socket peer."""
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR", "")


def _kunci(request, username):
    from .keamanan import alamat_bersama

    # A container network's gateway stands for every visitor: locking it would
    # lock everyone out, so only the username counts then.
    # Neither does an unknown address (the API reached without nginx).
    ip = ip_klien(request)
    daftar = [] if not ip or alamat_bersama(ip) else [f"ip:{ip}"]
    username = (username or "").replace("\x00", "")  # PostgreSQL refuses it
    if username:
        daftar.append(f"u:{username.strip().lower()[:150]}")
    return daftar


def _menit(sampai, sekarang):
    return max(1, -(-int((sampai - sekarang).total_seconds()) // 60))


def _batas(kunci):
    return BATAS_IP if kunci.startswith("ip:") else BATAS_USERNAME


def mulai_percobaan(request, username):
    """Take this attempt's place in the counts before its password is checked.

    Counting only after a failure let a burst of attempts sent at once all
    through the check before any of them was counted. Here each attempt is
    counted first, under a row lock, so at most BATAS_USERNAME (BATAS_IP) of
    them are ever checked; catat_gagal() / catat_berhasil() settle it after.
    Returns the minutes the attempt is refused for (nothing is counted
    then), or 0 to go ahead."""
    sekarang = timezone.now()
    with transaction.atomic():
        baris = []
        for kunci in _kunci(request, username):  # always the same order: no deadlock
            b, _ = GagalLogin.objects.select_for_update().get_or_create(kunci=kunci, defaults={"sejak": sekarang})
            # A new window, or a lock that has run out: counting starts again.
            if sekarang - b.sejak > JENDELA or (b.terkunci_sampai and b.terkunci_sampai <= sekarang):
                b.jumlah, b.sejak, b.terkunci_sampai = 0, sekarang, None
            if b.terkunci_sampai:
                return _menit(b.terkunci_sampai, sekarang)
            if b.jumlah >= _batas(kunci):
                # The limit is taken by attempts still being checked.
                return _menit(sekarang + KUNCI, sekarang)
            baris.append(b)
        for b in baris:
            b.jumlah += 1
            b.save()
    return 0


def catat_gagal(request, username):
    """The attempt mulai_percobaan() counted was a wrong password: lock the
    username or IP whose count is full."""
    sekarang = timezone.now()
    terkunci = False
    with transaction.atomic():
        for b in GagalLogin.objects.select_for_update().filter(kunci__in=_kunci(request, username)).order_by("kunci"):
            if b.jumlah >= _batas(b.kunci) and not (b.terkunci_sampai and b.terkunci_sampai > sekarang):
                b.terkunci_sampai = sekarang + KUNCI
                b.save(update_fields=["terkunci_sampai"])
                terkunci = True
    # Hacking Activity: every failure, and a lock as a heavier one.
    from .keamanan import catat
    from .models import AktivitasMencurigakan as A
    catat(request, A.Jenis.LOGIN_GAGAL, A.Tingkat.RENDAH, f"Nama pengguna: {username[:100]}")
    if terkunci:
        catat(request, A.Jenis.LOGIN_TERKUNCI, A.Tingkat.TINGGI, f"Dikunci {int(KUNCI.total_seconds() // 60)} menit: {username[:100]}")


def catat_berhasil(request, username):
    """The attempt mulai_percobaan() counted logged in: the username's count
    goes, and the IP gets its place back (a success is no failure)."""
    from django.db.models import F
    from django.db.models.functions import Greatest

    kunci = _kunci(request, username)
    GagalLogin.objects.filter(kunci__in=[k for k in kunci if k.startswith("u:")]).delete()
    GagalLogin.objects.filter(kunci__in=[k for k in kunci if k.startswith("ip:")], jumlah__gt=0).update(
        jumlah=Greatest(F("jumlah") - 1, 0),
    )


# The public Daftar Ketua Tim form says whether a username is taken, so it is
# throttled per client IP too: BATAS_DAFTAR sends within JENDELA, then KUNCI.
BATAS_DAFTAR = 20


def _kunci_daftar(request):
    return f"daftar-ip:{ip_klien(request)}"


def menit_terkunci_daftar(request):
    """Minutes left before this IP may send the Daftar form again, or 0."""
    sekarang = timezone.now()
    sampai = (
        GagalLogin.objects.filter(kunci=_kunci_daftar(request), terkunci_sampai__gt=sekarang)
        .values_list("terkunci_sampai", flat=True).first()
    )
    if sampai is None:
        return 0
    return max(1, -(-int((sampai - sekarang).total_seconds()) // 60))


def catat_daftar(request):
    """Count one send of the Daftar form from this IP."""
    sekarang = timezone.now()
    with transaction.atomic():
        baris, _ = GagalLogin.objects.select_for_update().get_or_create(
            kunci=_kunci_daftar(request), defaults={"sejak": sekarang},
        )
        if sekarang - baris.sejak > JENDELA:
            baris.jumlah, baris.sejak, baris.terkunci_sampai = 0, sekarang, None
        baris.jumlah += 1
        if baris.jumlah >= BATAS_DAFTAR:
            if not baris.terkunci_sampai:
                from .keamanan import catat
                from .models import AktivitasMencurigakan as A
                catat(request, A.Jenis.DAFTAR_SPAM, A.Tingkat.SEDANG, f"{baris.jumlah} kali kirim form Daftar dalam 15 menit")
            baris.terkunci_sampai = sekarang + KUNCI
        baris.save()
