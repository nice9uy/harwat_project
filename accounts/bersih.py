"""Once a day, by the scheduler (manage.py backup_otomatis --terus): drop the
rows nothing reads any more, which otherwise only pile up."""
import datetime

from django.core.management import call_command
from django.db.models import Q
from django.utils import timezone

_hari = None  # the day it was last done by this process


def bersihkan_harian(sekarang=None):
    global _hari
    from . import keamanan
    from .models import GagalLogin, RevokedToken

    sekarang = sekarang or timezone.now()
    hari = timezone.localdate(sekarang)
    if hari == _hari:
        return
    call_command("clearsessions")
    kemarin = sekarang - datetime.timedelta(days=1)
    # A row per username ever tried, made-up ones included.
    GagalLogin.objects.filter(Q(terkunci_sampai=None) | Q(terkunci_sampai__lt=sekarang), sejak__lt=kemarin).delete()
    RevokedToken.objects.filter(expires_at__lt=kemarin).delete()
    keamanan.bersihkan()
    _hari = hari
