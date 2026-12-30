"""Backup Otomatis (the second tab of the Backup menu, superuser only).

A backup of the database and every photo (accounts.backup, jenis "otomatis")
is made by itself every day or every week at the hour set, and a copy is sent
to another place: Nextcloud (or any WebDAV server) or an S3 bucket. The
newest ``simpan`` automatic backups are kept, here and there; older ones are
removed. Backups made by hand are never touched.

The work is done by ``manage.py backup_otomatis --terus``, run by the
``penjadwal`` container: once a minute it claims a run that is due (or asked
for with Jalankan Sekarang) under a row lock, so that one run happens once
however many schedulers there are.
"""
import base64
import datetime
import hashlib
import re
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlparse
from urllib.request import Request, urlopen

from cryptography.fernet import Fernet, InvalidToken
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import BackupOtomatis, RiwayatBackupOtomatis

SIMPAN_RIWAYAT = 100  # runs kept in the history
MACET = datetime.timedelta(hours=3)  # a run still "running" after this has died: taken over
BATAS_WAKTU = 300  # seconds one request to the destination may take
BATAS_UJI = 15  # Uji Koneksi's: it answers a page, which nginx gives up on sooner
PENJADWAL_HIDUP = datetime.timedelta(minutes=3)  # the scheduler checks in every minute
POLA_OTOMATIS = re.compile(r"^backup-\d{8}-\d{6}-otomatis\.zip$")
BERKAS_UJI = ".harwat-uji-koneksi.txt"


class GagalKirim(Exception):
    """The destination refused or could not be reached; says why."""


# --- Secrets ------------------------------------------------------------------

def _fernet():
    kunci = hashlib.sha256(b"harwat-backup-otomatis:" + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(kunci))


def enkripsi(teks):
    return _fernet().encrypt(teks.encode()).decode() if teks else ""


def dekripsi(token):
    """The secret, or "" when there is none or it can't be read (SECRET_KEY changed)."""
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return ""


# --- Schedule -----------------------------------------------------------------

def pengaturan():
    try:
        return BackupOtomatis.objects.get_or_create(pk=1)[0]
    except IntegrityError:  # made at the same moment elsewhere
        return BackupOtomatis.objects.get(pk=1)


def berikutnya(atur, sejak):
    """The first run time after ``sejak``: at ``jam``:00 (local time), every
    day, or every week on ``hari`` (0 = Monday)."""
    lokal = timezone.localtime(sejak)
    calon = lokal.replace(hour=atur.jam, minute=0, second=0, microsecond=0)
    if atur.frekuensi == BackupOtomatis.Frekuensi.MINGGUAN:
        calon += datetime.timedelta(days=(atur.hari - calon.weekday()) % 7)
        if calon <= lokal:
            calon += datetime.timedelta(days=7)
    elif calon <= lokal:
        calon += datetime.timedelta(days=1)
    return calon


def klaim(sekarang=None):
    """The settings if a run is due now (its time has come, or Jalankan
    Sekarang asked for one) and none is running, marked as running; else None.
    ``diminta`` on the result: asked for by hand."""
    sekarang = sekarang or timezone.now()
    pk = pengaturan().pk
    with transaction.atomic():
        atur = BackupOtomatis.objects.select_for_update().get(pk=pk)
        if atur.sedang_jalan_sejak and atur.sedang_jalan_sejak > sekarang - MACET:
            return None
        if atur.aktif and atur.berikutnya is None:  # switched on without a time (admin)
            atur.berikutnya = berikutnya(atur, sekarang)
            atur.save(update_fields=["berikutnya"])
        waktunya = bool(atur.aktif and atur.berikutnya and atur.berikutnya <= sekarang)
        if not (waktunya or atur.minta_jalan):
            return None
        atur.diminta = atur.minta_jalan and not waktunya
        atur.minta_jalan = False
        atur.sedang_jalan_sejak = sekarang
        if waktunya:
            atur.berikutnya = berikutnya(atur, sekarang)
        atur.save(update_fields=["minta_jalan", "sedang_jalan_sejak", "berikutnya"])
        return atur


def jalankan_bila_waktunya():
    """Run a backup if one is due; its history row, or None."""
    atur = klaim()
    if atur is None:
        return None
    return kerjakan(atur, manual=atur.diminta)


def kerjakan(atur, manual=False):
    """Make an automatic backup, thin out the old ones, send it to the
    destination. Never raises: the outcome is in the history row returned."""
    from . import backup

    riwayat = RiwayatBackupOtomatis.objects.create(manual=manual, tujuan=atur.tujuan)
    try:
        hilang = []
        berkas = backup.buat("otomatis", hilang)
        riwayat.nama_berkas, riwayat.ukuran = berkas.name, berkas.stat().st_size
        _rapikan_lokal(backup._dir(), atur.simpan)
        tujuan = tujuan_dari(atur)
        if tujuan is None:
            riwayat.pesan = "Tersimpan di server ini."
        else:
            tujuan.siapkan()
            tujuan.kirim(berkas)
            _rapikan(tujuan, atur.simpan, baru=berkas.name)
            riwayat.pesan = f"Tersimpan di server ini dan terkirim ke {tujuan.label}."
        riwayat.pesan += backup.pesan_hilang(hilang)
        riwayat.berhasil = True
    except GagalKirim as galat:
        riwayat.berhasil = False
        riwayat.pesan = f"Gagal mengirim: {galat}"[:2000]
    except Exception as galat:  # anything else: recorded, the scheduler goes on
        riwayat.berhasil = False
        riwayat.pesan = f"{type(galat).__name__}: {galat}"[:2000]
    finally:
        riwayat.selesai = timezone.now()
        riwayat.save()
        BackupOtomatis.objects.filter(pk=atur.pk).update(sedang_jalan_sejak=None)
        lama = list(RiwayatBackupOtomatis.objects.values_list("pk", flat=True)[SIMPAN_RIWAYAT:])
        if lama:
            RiwayatBackupOtomatis.objects.filter(pk__in=lama).delete()
    return riwayat


def _simpan_terbaru(nama, simpan):
    """Of the automatic backups among ``nama``, the ones beyond the newest ``simpan``."""
    otomatis = sorted(n for n in nama if POLA_OTOMATIS.match(n))
    return otomatis[:-simpan] if simpan > 0 else []


def _rapikan_lokal(folder, simpan):
    for nama in _simpan_terbaru([p.name for p in folder.iterdir()], simpan):
        (folder / nama).unlink(missing_ok=True)


def _rapikan(tujuan, simpan, baru):
    """Thin out the destination's automatic backups to the newest ``simpan``,
    counting only those this installation sent (its history, and ``baru``,
    just sent): another server's backups in the same folder are left alone."""
    milik = set(
        RiwayatBackupOtomatis.objects.filter(berhasil=True).exclude(nama_berkas="").values_list("nama_berkas", flat=True)
    ) | {baru}
    for nama in _simpan_terbaru([n for n in tujuan.daftar() if n in milik], simpan):
        tujuan.hapus(nama)


# --- Destinations -------------------------------------------------------------

def _bagian_folder(folder):
    """The folder's parts, without empty, "." or ".." ones."""
    return [b for b in (folder or "").strip().strip("/").split("/") if b and b not in (".", "..")]


class WebDav:
    """Nextcloud (or any WebDAV server). ``url``: the WebDAV address, for
    Nextcloud https://<server>/remote.php/dav/files/<user>/ (Files, Settings)."""

    label = "Nextcloud / WebDAV"

    def __init__(self, url, user, sandi, folder, batas_waktu=BATAS_WAKTU):
        self.batas_waktu = batas_waktu
        self.dasar = url.strip().rstrip("/") + "/"
        self.folder = _bagian_folder(folder)
        self.auth = "Basic " + base64.b64encode(f"{user}:{sandi}".encode()).decode()

    def _url(self, *bagian, folder=None):
        return self.dasar + "/".join(quote(b) for b in [*(self.folder if folder is None else folder), *bagian])

    def _minta(self, metode, url, data=None, header=None, boleh=()):
        permintaan = Request(url, data=data, method=metode, headers={"Authorization": self.auth, **(header or {})})
        try:
            with urlopen(permintaan, timeout=self.batas_waktu) as jawaban:
                return jawaban.read()
        except HTTPError as galat:
            if galat.code in boleh:
                return b""
            raise GagalKirim(f"HTTP {galat.code}: {galat.reason}") from None
        except (URLError, OSError) as galat:
            raise GagalKirim(f"Tidak bisa terhubung ke {urlparse(url).netloc}: {getattr(galat, 'reason', galat)}") from None

    def siapkan(self):
        """Make the folder, one level at a time (405: it is there already)."""
        for i in range(1, len(self.folder) + 1):
            self._minta("MKCOL", self._url(folder=self.folder[:i]) + "/", boleh=(405,))

    def kirim(self, berkas):
        with open(berkas, "rb") as isi:
            self._minta("PUT", self._url(berkas.name), data=isi, header={
                "Content-Length": str(berkas.stat().st_size), "Content-Type": "application/zip",
            })

    def daftar(self):
        url = self._url()
        isi = self._minta("PROPFIND", url if url.endswith("/") else url + "/", header={
            "Depth": "1", "Content-Type": "application/xml",
        }, data=b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>')
        try:
            akar = ET.fromstring(isi)
        except ET.ParseError:
            raise GagalKirim("Jawaban server WebDAV tidak bisa dibaca.") from None
        return [unquote(h.text.rstrip("/").rsplit("/", 1)[-1]) for h in akar.iter("{DAV:}href") if h.text]

    def hapus(self, nama):
        self._minta("DELETE", self._url(nama), boleh=(404,))

    def uji(self):
        self.siapkan()
        self._minta("PUT", self._url(BERKAS_UJI), data=b"ok", header={"Content-Type": "text/plain"})
        self.hapus(BERKAS_UJI)


class S3:
    """An S3 bucket: AWS, or any S3-compatible service (MinIO, Backblaze B2,
    Wasabi, Garage...) at ``s3_endpoint``."""

    label = "penyimpanan S3"

    def __init__(self, atur, uji=False):
        import boto3
        from botocore.config import Config

        self.bucket = atur.s3_bucket
        awalan = "/".join(_bagian_folder(atur.folder))
        self.awalan = f"{awalan}/" if awalan else ""
        self.klien = boto3.client(
            "s3",
            endpoint_url=atur.s3_endpoint or None,
            region_name=atur.s3_region or None,
            aws_access_key_id=atur.s3_access_key,
            aws_secret_access_key=dekripsi(atur.s3_secret),
            config=Config(
                # Uji Koneksi: one quick try; a backup upload: patient.
                connect_timeout=BATAS_UJI if uji else 30, read_timeout=BATAS_UJI if uji else BATAS_WAKTU,
                retries={"max_attempts": 1 if uji else 3},
                # Self-hosted services rarely have a name per bucket.
                s3={"addressing_style": "path"} if atur.s3_endpoint else {},
            ),
        )

    def _jalankan(self, fungsi, *args, **kwargs):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return fungsi(*args, **kwargs)
        except (BotoCoreError, ClientError) as galat:
            raise GagalKirim(str(galat)) from None

    def siapkan(self):
        pass

    def kirim(self, berkas):
        self._jalankan(self.klien.upload_file, str(berkas), self.bucket, self.awalan + berkas.name)

    def daftar(self):
        def semua():
            hasil = []
            for halaman in self.klien.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self.awalan):
                for obj in halaman.get("Contents", []):
                    sisa = obj["Key"][len(self.awalan):]
                    if "/" not in sisa:
                        hasil.append(sisa)
            return hasil
        return self._jalankan(semua)

    def hapus(self, nama):
        self._jalankan(self.klien.delete_object, Bucket=self.bucket, Key=self.awalan + nama)

    def uji(self):
        self._jalankan(self.klien.put_object, Bucket=self.bucket, Key=self.awalan + BERKAS_UJI, Body=b"ok")
        self.hapus(BERKAS_UJI)


def tujuan_dari(atur, uji=False):
    """The destination of the settings ``atur``, or None for "only here".
    ``uji``: for Uji Koneksi, which gives up after BATAS_UJI seconds."""
    if atur.tujuan == BackupOtomatis.Tujuan.WEBDAV:
        return WebDav(atur.webdav_url, atur.webdav_user, dekripsi(atur.webdav_sandi), atur.folder,
                      batas_waktu=BATAS_UJI if uji else BATAS_WAKTU)
    if atur.tujuan == BackupOtomatis.Tujuan.S3:
        return S3(atur, uji=uji)
    return None


# --- The tab ------------------------------------------------------------------

def _kelas_input():
    from .forms import TEXT_INPUT_CLASSES

    return TEXT_INPUT_CLASSES


class BackupOtomatisForm(forms.ModelForm):
    # The passwords are never sent back to the page: blank keeps the stored one.
    webdav_sandi_baru = forms.CharField(required=False, strip=False, widget=forms.PasswordInput(render_value=False))
    s3_secret_baru = forms.CharField(required=False, strip=False, widget=forms.PasswordInput(render_value=False))
    jam = forms.TypedChoiceField(coerce=int, choices=[(j, f"{j:02d}:00") for j in range(24)])
    hari = forms.TypedChoiceField(coerce=int, choices=list(enumerate(
        ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"])))
    simpan = forms.IntegerField(min_value=1, max_value=60)

    class Meta:
        model = BackupOtomatis
        fields = [
            "aktif", "frekuensi", "jam", "hari", "simpan", "tujuan", "folder",
            "webdav_url", "webdav_user", "s3_endpoint", "s3_bucket", "s3_region", "s3_access_key",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nama, field in self.fields.items():
            if nama != "aktif":
                field.widget.attrs.setdefault("class", _kelas_input())
        # The tab shows the fields of the chosen destination and frequency only.
        self.fields["tujuan"].widget.attrs["x-model"] = "tujuan"
        self.fields["frekuensi"].widget.attrs["x-model"] = "frekuensi"
        self.fields["aktif"].widget.attrs["class"] = "h-4 w-4 rounded border-slate-300 text-green-600 focus:ring-gold/40"
        self.fields["webdav_url"].widget.attrs["placeholder"] = "https://cloud.contoh.id/remote.php/dav/files/nama/"
        self.fields["s3_endpoint"].widget.attrs["placeholder"] = "kosongkan untuk AWS S3"
        self.fields["webdav_sandi_baru"].widget.attrs["placeholder"] = (
            "tersimpan; isi untuk mengganti" if self.instance.webdav_sandi else "app password Nextcloud")
        self.fields["s3_secret_baru"].widget.attrs["placeholder"] = (
            "tersimpan; isi untuk mengganti" if self.instance.s3_secret else "secret access key")

    def _wajib(self, *nama):
        for n in nama:
            if not self.cleaned_data.get(n):
                self.add_error(n, "Wajib diisi.")

    def clean(self):
        data = super().clean()
        tujuan = data.get("tujuan")
        if tujuan == BackupOtomatis.Tujuan.WEBDAV:
            self._wajib("webdav_url", "webdav_user")
            if not data.get("webdav_sandi_baru") and not self.instance.webdav_sandi:
                self.add_error("webdav_sandi_baru", "Wajib diisi.")
        elif tujuan == BackupOtomatis.Tujuan.S3:
            self._wajib("s3_bucket", "s3_access_key")
            if not data.get("s3_secret_baru") and not self.instance.s3_secret:
                self.add_error("s3_secret_baru", "Wajib diisi.")
        for nama in ("webdav_url", "s3_endpoint"):
            if data.get(nama) and urlparse(data[nama]).scheme not in ("http", "https"):
                self.add_error(nama, "Alamat harus diawali http:// atau https://.")
        return data

    def save(self, user=None):
        atur = super().save(commit=False)
        if self.cleaned_data.get("webdav_sandi_baru"):
            atur.webdav_sandi = enkripsi(self.cleaned_data["webdav_sandi_baru"])
        if self.cleaned_data.get("s3_secret_baru"):
            atur.s3_secret = enkripsi(self.cleaned_data["s3_secret_baru"])
        atur.berikutnya = berikutnya(atur, timezone.now()) if atur.aktif else None
        atur.diubah_oleh = user
        # Only what the page sets: the scheduler's columns (running since,
        # run now, last seen) may have changed since the page was opened.
        atur.save(update_fields=[
            *self._meta.fields, "webdav_sandi", "s3_secret", "berikutnya", "diubah_oleh", "diubah_pada",
        ])
        return atur


def konteks(form=None):
    """What the Backup Otomatis tab shows."""
    atur = pengaturan()
    sekarang = timezone.now()
    return {
        "atur": atur,
        "form": form or BackupOtomatisForm(instance=atur),
        "riwayat": RiwayatBackupOtomatis.objects.all()[:20],
        "penjadwal_hidup": bool(atur.penjadwal_terakhir and atur.penjadwal_terakhir > sekarang - PENJADWAL_HIDUP),
        "sedang_jalan": bool(atur.sedang_jalan_sejak and atur.sedang_jalan_sejak > sekarang - MACET),
    }


def _superuser(request):
    if not request.user.is_superuser:
        raise Http404


def _ke_tab():
    return redirect(reverse("accounts:backup") + "?tab=otomatis")


@login_required
@require_POST
def simpan_view(request):
    _superuser(request)
    form = BackupOtomatisForm(request.POST, instance=pengaturan())
    if not form.is_valid():
        from .backup import konteks_backup

        return render(request, "accounts/backup.html", {**konteks_backup(), **konteks(form), "tab": "otomatis"})
    atur = form.save(user=request.user)
    if atur.aktif:
        messages.success(request, f"Backup otomatis aktif. Berikutnya: {timezone.localtime(atur.berikutnya):%d-%m-%Y %H:%M} WIB.")
    else:
        messages.success(request, "Pengaturan disimpan. Backup otomatis tidak aktif.")
    return _ke_tab()


@login_required
@require_POST
def uji_view(request):
    _superuser(request)
    atur = pengaturan()
    tujuan = tujuan_dari(atur, uji=True)
    if tujuan is None:
        messages.info(request, "Tujuan: hanya di server ini. Tidak ada koneksi yang perlu diuji.")
        return _ke_tab()
    try:
        tujuan.uji()
    except GagalKirim as galat:
        messages.error(request, f"Koneksi ke {tujuan.label} gagal: {galat}")
    except Exception as galat:  # e.g. a malformed address
        messages.error(request, f"Koneksi ke {tujuan.label} gagal: {type(galat).__name__}: {galat}")
    else:
        messages.success(request, f"Koneksi berhasil: file uji berhasil ditulis dan dihapus di {tujuan.label}.")
    return _ke_tab()


@login_required
@require_POST
def jalankan_view(request):
    _superuser(request)
    atur = pengaturan()
    BackupOtomatis.objects.filter(pk=atur.pk).update(minta_jalan=True)
    if konteks()["penjadwal_hidup"]:
        messages.success(request, "Backup akan dijalankan oleh penjadwal dalam ±1 menit. Muat ulang halaman untuk melihat hasilnya.")
    else:
        messages.warning(request, "Permintaan dicatat, tetapi penjadwal belum berjalan: backup baru dibuat setelah kontainer penjadwal aktif.")
    return _ke_tab()
