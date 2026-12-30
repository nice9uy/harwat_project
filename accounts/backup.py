"""Backup menu (superuser only): make, list, download, upload and delete
backups (the database zipped together with the uploaded photos), and restore
one: put the data and the photos back as they were when it was made."""
import contextlib
import datetime
import fcntl
import json
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command
from django.core.management.color import no_style
from django.db import DatabaseError, connection, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.operations import RenameField, RenameModel, RunPython, RunSQL, SeparateDatabaseAndState
from django.db.migrations.recorder import MigrationRecorder
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

# backup-<yyyymmdd>-<hhmmss>-<database|lengkap|otomatis>.<ext>: the only names served or deleted.
POLA_NAMA = re.compile(r"^backup-\d{8}-\d{6}-(database|lengkap|otomatis)\.(sqlite3|json|zip)$")
# "otomatis": made by Backup Otomatis (accounts.backup_otomatis), a zip like
# "lengkap"; only these are thinned out by it.
JENIS = {"database": "Database", "lengkap": "Database + foto", "otomatis": "Database + foto (otomatis)"}


def _superuser(request):
    if not request.user.is_superuser:
        raise Http404


def _dir():
    path = Path(settings.BACKUP_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _salin_database(tujuan):
    """A consistent copy of the database at ``tujuan`` (without its suffix):
    SQLite's own online backup, or a JSON dump for any other engine. Returns the file."""
    if connection.vendor == "sqlite":
        berkas = tujuan.with_suffix(".sqlite3")
        connection.ensure_connection()
        salinan = sqlite3.connect(berkas)
        try:
            connection.connection.backup(salinan)
        finally:
            salinan.close()
        return berkas
    return _dump_json(tujuan)


def _dump_json(tujuan):
    berkas = tujuan.with_suffix(".json")
    with open(berkas, "w", encoding="utf-8") as f, transaction.atomic():
        # One snapshot for every table: dumpdata reads them one by one, and a
        # row saved meanwhile could point at one its table was read without,
        # a backup that can't be restored.
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        # Permissions have other ids on another server: groups and users name
        # theirs (natural keys), the table itself stays that server's own.
        call_command(
            "dumpdata", "--natural-foreign", "--exclude", "contenttypes", "--exclude", "auth.permission",
            "--exclude", "sessions", stdout=f,
        )
    return berkas


def _beri_nama(sementara, jenis):
    """Move the finished file ``sementara`` to backup-<now>-<jenis>, or a
    second later for as long as that name is taken; returns it. The name is
    claimed first (a file only one process can create), so two backups that
    end within one second never overwrite each other."""
    waktu = timezone.localtime()
    while True:
        nama = f"backup-{waktu:%Y%m%d-%H%M%S}-{jenis}"
        klaim = _dir() / f".{nama}.klaim"
        waktu += datetime.timedelta(seconds=1)
        try:
            klaim.touch(exist_ok=False)
        except FileExistsError:
            continue
        try:
            if not any(_dir().glob(f"{nama}.*")):
                return sementara.replace(_dir() / f"{nama}{sementara.suffix}")
        finally:
            klaim.unlink(missing_ok=True)


@contextlib.contextmanager
def _folder_sementara():
    """A folder for a file still being made, out of the list's sight and
    removed afterwards; also clears what a killed run left a day ago."""
    batas = time.time() - 24 * 3600
    for pola in (".buat-*", ".pulih-*", ".backup-*.klaim"):
        for sisa in _dir().glob(pola):
            with contextlib.suppress(OSError):
                if sisa.stat().st_mtime < batas:
                    shutil.rmtree(sisa) if sisa.is_dir() else sisa.unlink()
    folder = Path(tempfile.mkdtemp(prefix=".buat-", dir=_dir()))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def buat(jenis, hilang=None):
    """Make a backup now; ``jenis``: "database", or "lengkap" (or "otomatis",
    by Backup Otomatis) for a zip of the database and every uploaded photo.
    Returns the file, listed only once it is whole. ``hilang``: a list that
    gets the names of photos deleted while it was made (they are left out)."""
    with _folder_sementara() as folder:
        return _beri_nama(_buat(folder / "database", jenis, [] if hilang is None else hilang), jenis)


def _buat(tujuan, jenis, hilang):
    database = _salin_database(tujuan)
    if jenis == "database" and database.suffix == ".sqlite3":
        return database
    arsip = tujuan.with_name("arsip.zip")
    with zipfile.ZipFile(arsip, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(database, f"database{database.suffix}")
        if database.suffix == ".json":  # a SQLite copy holds this itself
            z.writestr(VERSI_DI_ZIP, json.dumps({"migrasi": sorted(MigrationRecorder(connection).applied_migrations())}))
        for foto in [] if jenis == "database" else _semua_media():
            try:
                with default_storage.open(foto, "rb") as f:
                    isi = f.read()
            except FileNotFoundError:  # deleted or replaced since the list was made
                hilang.append(foto)
                continue
            # Photos are JPEG already: stored as they are, not squeezed again.
            z.writestr(zipfile.ZipInfo.from_file(database, f"media/{foto}"), isi, zipfile.ZIP_STORED)
    return arsip


# What buat() raises when the disk, the storage or the database fails.
GAGAL_BUAT = (OSError, sqlite3.Error, DatabaseError, CommandError)

# Typed into the restore form before anything is replaced.
KATA_PULIHKAN = "PULIHKAN"
# Kept through a restore from a JSON dump: the dump leaves content types and
# sessions out (and its permissions point at these very rows).
TABEL_TETAP = {"django_content_type", "auth_permission", "django_session", "django_migrations"}
DATABASE_DI_ZIP = ("database.sqlite3", "database.json")
# Next to database.json: the migrations its data had been through.
VERSI_DI_ZIP = "versi.json"
# A migration with one of these moves data; the others only change tables.
UBAH_DATA = (RunPython, RunSQL, RenameField, RenameModel, SeparateDatabaseAndState)


class BackupTidakCocok(Exception):
    """The file is not a backup this installation can restore; says why."""


def _periksa_versi(migrasi, dimigrasi_ulang):
    """Refuse a backup whose data (been through ``migrasi``: (app, name)
    pairs) doesn't fit this version of the app: from a newer one, or, unless
    it is migrated after the restore (``dimigrasi_ulang``), from before a
    migration that moved data, which would silently be lost."""
    migrasi = {tuple(m) for m in migrasi}
    disk = MigrationLoader(connection).disk_migrations
    app = {a for a, _ in disk}
    asing = sorted(m for m in migrasi - set(disk) - set(MigrationRecorder(connection).applied_migrations()) if m[0] in app)
    if asing:
        raise BackupTidakCocok(
            f"Backup ini dibuat oleh versi aplikasi yang lebih baru ({'.'.join(asing[-1])}). Perbarui aplikasi dulu."
        )
    if dimigrasi_ulang:
        return
    kurang = sorted(
        kunci for kunci, m in disk.items()
        if kunci not in migrasi and any(isinstance(o, UBAH_DATA) for o in m.operations)
    )
    if kurang:
        raise BackupTidakCocok(
            f"Backup ini dibuat sebelum susunan data berubah ({'.'.join(kurang[0])}), sehingga sebagian isinya akan hilang. "
            "Pulihkan di server lain yang databasenya kosong dengan aplikasi versi saat backup itu dibuat, perbarui aplikasi "
            "di sana, lalu buat backup baru dan pulihkan backup baru itu di sini. Jangan memasang versi lama di server ini "
            "(langkahnya ada di README, bagian Backup)."
        )


def tanpa_versi(berkas):
    """Whether ``berkas`` is a JSON backup from before they carried their version."""
    if berkas.suffix != ".zip":
        return berkas.suffix == ".json"
    try:
        with zipfile.ZipFile(berkas) as arsip:
            return "database.json" in arsip.namelist() and VERSI_DI_ZIP not in arsip.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def _pulihkan_database(berkas):
    """Replace the database's contents with those of ``berkas``: a SQLite
    copy (only onto SQLite; migrated afterwards, in case it is from an older
    version) or a JSON dump (every table emptied, then loaded, all or nothing)."""
    if berkas.suffix == ".sqlite3":
        if connection.vendor != "sqlite":
            raise BackupTidakCocok("Backup ini berupa file SQLite, sedangkan aplikasi sekarang memakai PostgreSQL.")
        sumber = sqlite3.connect(f"file:{berkas}?mode=ro", uri=True)
        try:
            try:
                migrasi = sumber.execute("select app, name from django_migrations").fetchall()
            except sqlite3.Error:
                raise BackupTidakCocok("File ini bukan database aplikasi.") from None
            _periksa_versi(migrasi, dimigrasi_ulang=True)
            connection.ensure_connection()
            sumber.backup(connection.connection)
        finally:
            sumber.close()
        connection.close()
        call_command("migrate", "--noinput", verbosity=0)
        return
    with transaction.atomic():
        tabel = [
            t for t in connection.introspection.django_table_names(only_existing=True, include_views=False)
            if t not in TABEL_TETAP
        ]
        connection.ops.execute_sql_flush(
            connection.ops.sql_flush(no_style(), tabel, reset_sequences=True, allow_cascade=True)
        )
        # A dump from an older version may name fields that are gone since.
        # An older dump may still hold the permissions (see _dump_json).
        call_command("loaddata", str(berkas), ignorenonexistent=True, exclude=["auth.permission"], verbosity=0)


def _pulihkan_media(arsip):
    """Put the photos of the open backup zip ``arsip`` back into the storage,
    over the ones of the same name. Photos uploaded since stay. Returns how many."""
    jumlah = 0
    for nama in arsip.namelist():
        if not nama.startswith("media/") or nama.endswith("/"):
            continue
        tujuan = nama[len("media/"):]
        if not tujuan or tujuan.startswith("/") or ".." in tujuan.split("/"):
            continue
        if default_storage.exists(tujuan):
            default_storage.delete(tujuan)
        default_storage.save(tujuan, ContentFile(arsip.read(nama)))
        jumlah += 1
    return jumlah


def pulihkan(berkas):
    """Restore the backup ``berkas`` (a zip of database and photos, or a
    database copy on its own). Returns how many photos were put back."""
    foto = 0
    if berkas.suffix == ".zip":
        with zipfile.ZipFile(berkas) as arsip:
            nama_db = next((n for n in DATABASE_DI_ZIP if n in arsip.namelist()), None)
            if nama_db is None:
                raise BackupTidakCocok("File zip ini tidak berisi database aplikasi.")
            if VERSI_DI_ZIP in arsip.namelist():
                _periksa_versi(json.loads(arsip.read(VERSI_DI_ZIP))["migrasi"], dimigrasi_ulang=False)
            sementara = _dir() / f".pulih-{uuid.uuid4().hex}{Path(nama_db).suffix}"
            try:
                with arsip.open(nama_db) as sumber, open(sementara, "wb") as tujuan:
                    while potongan := sumber.read(1024 * 1024):
                        tujuan.write(potongan)
                _pulihkan_database(sementara)
                foto = _pulihkan_media(arsip)
            finally:
                sementara.unlink(missing_ok=True)
    else:
        _pulihkan_database(berkas)
    _keadaan_diam()
    # The WireGuard server's config follows the peers now in the database.
    from .vpn_utils import tulis_server_conf
    try:
        tulis_server_conf()
    except OSError:
        pass
    return foto


def _keadaan_diam():
    """What a backup says was going on when it was made is over: the automatic
    backup that made it, and the maintenance mode a safety copy is made in."""
    from .keamanan import lupakan_pemeliharaan
    from .models import BackupOtomatis, Pemeliharaan, RiwayatBackupOtomatis

    Pemeliharaan.objects.update(aktif=False)
    lupakan_pemeliharaan()
    BackupOtomatis.objects.update(sedang_jalan_sejak=None, minta_jalan=False)
    RiwayatBackupOtomatis.objects.filter(berhasil=None).update(
        berhasil=False, selesai=timezone.now(), pesan="Hasilnya tidak tercatat: data dipulihkan dari backup ini.",
    )


def _semua_media(awalan=""):
    """Names of every uploaded file, wherever the storage keeps them (the
    disk, or the Garage bucket in production), sorted."""
    try:
        folder, berkas = default_storage.listdir(awalan)
    except (FileNotFoundError, NotADirectoryError):
        return []
    hasil = [f"{awalan}{nama}" for nama in berkas if nama]
    for nama in folder:
        if nama:
            hasil += _semua_media(f"{awalan}{nama}/")
    return sorted(hasil)


def daftar():
    """The backups on disk, newest first."""
    hasil = []
    for berkas in _dir().iterdir():
        cocok = POLA_NAMA.match(berkas.name)
        if cocok and berkas.is_file():
            info = berkas.stat()
            hasil.append({
                "nama": berkas.name, "jenis": JENIS[cocok.group(1)], "ukuran": info.st_size,
                "waktu": timezone.datetime.fromtimestamp(info.st_mtime, tz=timezone.get_current_timezone()),
            })
    return sorted(hasil, key=lambda b: b["nama"], reverse=True)


def _berkas(nama):
    """The backup file called ``nama``, or 404 (also for anything that isn't a backup's name)."""
    berkas = _dir() / nama
    if not POLA_NAMA.match(nama) or not berkas.is_file():
        raise Http404
    return berkas


def konteks_backup():
    """What the Backup tab shows: the backups here."""
    semua = daftar()
    return {
        "backup_list": semua, "total": sum(b["ukuran"] for b in semua), "folder": _dir(),
        "unggah_maks": settings.BOLT_MAX_UPLOAD_SIZE,
    }


def pesan_hilang(hilang):
    return f" {len(hilang)} foto dilewati karena dihapus saat backup berjalan." if hilang else ""


@login_required
def backup_view(request):
    """Two tabs (?tab=): the backups here, and Backup Otomatis (accounts.backup_otomatis)."""
    _superuser(request)
    if request.GET.get("tab") == "otomatis":
        from . import backup_otomatis

        return render(request, "accounts/backup.html", {**konteks_backup(), **backup_otomatis.konteks(), "tab": "otomatis"})
    return render(request, "accounts/backup.html", {**konteks_backup(), "tab": "backup"})


@login_required
@require_POST
def backup_buat(request):
    _superuser(request)
    # One button: everything (database and photos). "database" alone is
    # still made on request (redeploy.sh, before it replaces the containers).
    jenis = request.POST.get("jenis", "lengkap")
    if jenis not in ("database", "lengkap"):
        raise Http404
    hilang = []
    try:
        berkas = buat(jenis, hilang)
    except GAGAL_BUAT as galat:
        messages.error(request, f"Backup gagal dibuat: {galat}")
    else:
        messages.success(request, f"Backup {berkas.name} berhasil dibuat.{pesan_hilang(hilang)}")
    return redirect("accounts:backup")


@login_required
def backup_unduh(request, nama):
    _superuser(request)
    return FileResponse(open(_berkas(nama), "rb"), as_attachment=True, filename=nama)


@login_required
def backup_hapus(request, nama):
    """GET: confirmation for the modal. POST: delete the backup file."""
    _superuser(request)
    from . import captcha_hapus

    berkas = _berkas(nama)
    if request.method == "POST":
        if not captcha_hapus.cocok(request, f"backup:{nama}"):
            return redirect("accounts:backup")
        berkas.unlink()
        messages.success(request, f"Backup {nama} berhasil dihapus.")
        return redirect("accounts:backup")
    return render(request, "accounts/_backup_hapus.html", {"nama": nama, "captcha_kode": captcha_hapus.buat(request, f"backup:{nama}")})


@login_required
@require_POST
def backup_unggah(request):
    """Add a backup made elsewhere (downloaded here before, or from another
    server) to the list, from where it can be restored. Only a backup zip:
    one holding the database at its top."""
    _superuser(request)
    berkas = request.FILES.get("berkas")
    if berkas is None:
        messages.error(request, "Pilih file backup (.zip) terlebih dahulu.")
        return redirect("accounts:backup")
    if berkas.size > settings.BOLT_MAX_UPLOAD_SIZE:
        messages.error(request, "File backup terlalu besar.")
        return redirect("accounts:backup")
    try:
        with _folder_sementara() as folder:
            sementara = folder / "arsip.zip"
            with open(sementara, "wb") as f:
                for potongan in berkas.chunks():
                    f.write(potongan)
            try:
                with zipfile.ZipFile(sementara) as arsip:
                    sah = any(n in arsip.namelist() for n in DATABASE_DI_ZIP)
            except zipfile.BadZipFile:
                sah = False
            if not sah:
                messages.error(request, "File itu bukan backup aplikasi ini (harus file .zip hasil unduhan menu Backup).")
                return redirect("accounts:backup")
            tujuan = _beri_nama(sementara, "lengkap")
    except OSError as galat:
        messages.error(request, f"Backup gagal diunggah: {galat}")
        return redirect("accounts:backup")
    messages.success(request, f"Backup diunggah sebagai {tujuan.name}. Tekan Pulihkan pada baris itu untuk memakainya.")
    return redirect("accounts:backup")


# Before a restore the app is closed this long: the other processes read the
# maintenance state again every 5 seconds, and a form being saved can finish.
JEDA_TUTUP = 6


@contextlib.contextmanager
def _aplikasi_ditutup():
    """Maintenance mode around a restore: what others save meanwhile would be
    lost without a word. Afterwards it is as it was before, whatever the
    backup says."""
    from django.contrib.auth.models import User

    from . import keamanan
    from .models import Pemeliharaan

    semula = Pemeliharaan.objects.first()
    if semula is None or not semula.aktif:
        Pemeliharaan.objects.all().delete()
        Pemeliharaan.objects.create(aktif=True, pesan="Data sedang dipulihkan dari backup.")
        keamanan.lupakan_pemeliharaan()
        time.sleep(JEDA_TUTUP)
    try:
        yield
    finally:
        Pemeliharaan.objects.all().delete()
        if semula is not None:
            if not User.objects.filter(pk=semula.diubah_oleh_id).exists():
                semula.diubah_oleh = None
            semula.save(force_insert=True)
        keamanan.lupakan_pemeliharaan()


@contextlib.contextmanager
def _kunci_pulih():
    """Yields whether this is the only restore under way (the backup folder is
    shared by the app's processes; a killed one lets go by itself)."""
    with open(_dir() / ".pulih.kunci", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


@login_required
def backup_pulihkan(request, nama):
    """GET: confirmation for the modal. POST (with KATA_PULIHKAN typed): make
    a backup of the present state first, so the restore can be undone, then
    restore ``nama``, with the app closed to everyone else meanwhile."""
    _superuser(request)
    berkas = _berkas(nama)
    if request.method != "POST":
        return render(request, "accounts/_backup_pulihkan.html", {
            "nama": nama, "kata": KATA_PULIHKAN, "tanpa_versi": tanpa_versi(berkas),
        })
    if request.POST.get("konfirmasi", "").strip().upper() != KATA_PULIHKAN:
        messages.error(request, f"Pemulihan dibatalkan: ketik {KATA_PULIHKAN} untuk melanjutkan.")
        return redirect("accounts:backup")
    with _kunci_pulih() as sendiri:
        if not sendiri:
            messages.error(request, "Pemulihan lain sedang berjalan. Tunggu sampai selesai.")
            return redirect("accounts:backup")
        with _aplikasi_ditutup():
            _pulihkan_dengan_pengaman(request, berkas)
    return redirect("accounts:backup")


def _pulihkan_dengan_pengaman(request, berkas):
    try:
        pengaman = buat("lengkap")
    except GAGAL_BUAT as galat:
        messages.error(request, f"Pemulihan dibatalkan: backup pengaman gagal dibuat ({galat}).")
        return
    try:
        foto = pulihkan(berkas)
    except BackupTidakCocok as galat:
        messages.error(request, f"Pemulihan gagal: {galat} Data tidak berubah.")
    except Exception as galat:  # a dump that does not load: nothing was replaced (all or nothing)
        messages.error(
            request,
            f"Pemulihan gagal: {type(galat).__name__}: {str(galat)[:200]}. "
            f"Keadaan sebelum pemulihan tersimpan di {pengaman.name}.",
        )
    else:
        # The session table may have been replaced: write this one back.
        request.session.modified = True
        messages.success(
            request,
            f"Data dipulihkan dari {berkas.name} ({foto} foto). Keadaan sebelumnya tersimpan di {pengaman.name}.",
        )
