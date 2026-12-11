"""Backup Otomatis: scheduled backups, copied to Nextcloud (WebDAV) or S3."""
import base64
import datetime
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import backup, backup_otomatis as bo
from accounts.models import BackupOtomatis, RiwayatBackupOtomatis

WIB = ZoneInfo("Asia/Jakarta")


def _wib(*args):
    return datetime.datetime(*args, tzinfo=WIB)


class JadwalTests(TestCase):
    def test_daily_runs_today_if_the_hour_is_still_ahead_else_tomorrow(self):
        atur = BackupOtomatis(frekuensi="harian", jam=2)
        self.assertEqual(bo.berikutnya(atur, _wib(2026, 12, 11, 1, 30)), _wib(2026, 12, 11, 2, 0))
        self.assertEqual(bo.berikutnya(atur, _wib(2026, 12, 11, 2, 0)), _wib(2026, 12, 12, 2, 0))
        self.assertEqual(bo.berikutnya(atur, _wib(2026, 12, 11, 23, 0)), _wib(2026, 12, 12, 2, 0))

    def test_weekly_runs_on_its_day(self):
        # 2026-12-11 is a Friday (weekday 4).
        atur = BackupOtomatis(frekuensi="mingguan", jam=3, hari=0)  # Monday
        self.assertEqual(bo.berikutnya(atur, _wib(2026, 12, 11, 10, 0)), _wib(2026, 12, 14, 3, 0))
        atur.hari = 4
        self.assertEqual(bo.berikutnya(atur, _wib(2026, 12, 11, 1, 0)), _wib(2026, 12, 11, 3, 0))
        self.assertEqual(bo.berikutnya(atur, _wib(2026, 12, 11, 3, 0)), _wib(2026, 12, 18, 3, 0))


class EnkripsiTests(TestCase):
    def test_secrets_are_stored_encrypted(self):
        token = bo.enkripsi("sandi-rahasia")
        self.assertNotIn("sandi-rahasia", token)
        self.assertEqual(bo.dekripsi(token), "sandi-rahasia")
        self.assertEqual(bo.dekripsi(""), "")

    def test_a_token_from_another_secret_key_reads_as_empty(self):
        token = bo.enkripsi("x")
        with override_settings(SECRET_KEY="kunci-lain-" + "a" * 50):
            self.assertEqual(bo.dekripsi(token), "")


class KlaimTests(TestCase):
    def setUp(self):
        self.atur = bo.pengaturan()
        self.atur.aktif = True
        self.atur.berikutnya = timezone.now() - datetime.timedelta(minutes=1)
        self.atur.save()

    def test_a_due_run_is_claimed_once(self):
        self.assertIsNotNone(bo.klaim())
        self.assertIsNone(bo.klaim())  # running, and the next one is in the future
        self.atur.refresh_from_db()
        self.assertGreater(self.atur.berikutnya, timezone.now())
        self.assertIsNotNone(self.atur.sedang_jalan_sejak)

    def test_not_due_or_off_is_not_claimed(self):
        BackupOtomatis.objects.update(berikutnya=timezone.now() + datetime.timedelta(hours=1))
        self.assertIsNone(bo.klaim())
        BackupOtomatis.objects.update(aktif=False, berikutnya=timezone.now() - datetime.timedelta(hours=1))
        self.assertIsNone(bo.klaim())

    def test_run_now_is_claimed_even_when_off(self):
        BackupOtomatis.objects.update(aktif=False, minta_jalan=True, berikutnya=None)
        atur = bo.klaim()
        self.assertIsNotNone(atur)
        self.assertTrue(atur.diminta)
        self.atur.refresh_from_db()
        self.assertFalse(self.atur.minta_jalan)

    def test_a_stuck_run_is_taken_over_after_a_while(self):
        BackupOtomatis.objects.update(sedang_jalan_sejak=timezone.now() - datetime.timedelta(minutes=5))
        self.assertIsNone(bo.klaim())
        BackupOtomatis.objects.update(sedang_jalan_sejak=timezone.now() - bo.MACET - datetime.timedelta(minutes=1))
        self.assertIsNotNone(bo.klaim())


class _DavPalsu(BaseHTTPRequestHandler):
    """A tiny WebDAV server: MKCOL, PUT, PROPFIND (depth 1), DELETE, Basic auth."""

    berkas = {}
    folder = set()
    sandi = ("budi", "app-pass")

    def log_message(self, *args):
        pass

    def _boleh(self):
        harap = "Basic " + base64.b64encode(":".join(self.sandi).encode()).decode()
        if self.headers.get("Authorization") != harap:
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False
        return True

    def _jalur(self):
        return unquote(urlparse(self.path).path).rstrip("/")

    def _jawab(self, kode, isi=b""):
        self.send_response(kode)
        self.send_header("Content-Length", str(len(isi)))
        self.end_headers()
        self.wfile.write(isi)

    def do_MKCOL(self):
        if not self._boleh():
            return
        if self._jalur() in self.folder:
            return self._jawab(405)
        self.folder.add(self._jalur())
        self._jawab(201)

    def do_PUT(self):
        if not self._boleh():
            return
        self.berkas[self._jalur()] = self.rfile.read(int(self.headers["Content-Length"]))
        self._jawab(201)

    def do_DELETE(self):
        if not self._boleh():
            return
        self.berkas.pop(self._jalur(), None)
        self._jawab(204)

    def do_PROPFIND(self):
        if not self._boleh():
            return
        induk = self._jalur()
        if induk not in self.folder:
            return self._jawab(404)
        hrefs = [induk + "/"] + [p for p in self.berkas if p.rsplit("/", 1)[0] == induk]
        isi = '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">' + "".join(
            f"<d:response><d:href>{h.replace(' ', '%20')}</d:href></d:response>" for h in hrefs
        ) + "</d:multistatus>"
        self._jawab(207, isi.encode())


class _Dasar(TransactionTestCase):
    # Not a TestCase: SQLite can't copy a database from inside a transaction
    # (accounts.tests_backup); the scheduler runs outside one too.

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        media = Path(self.tmp.name) / "media"
        (media / "kendaraan").mkdir(parents=True)
        (media / "kendaraan" / "a.jpg").write_bytes(b"foto")
        override = override_settings(BACKUP_DIR=Path(self.tmp.name) / "backup", MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)

    def _atur(self, **kwargs):
        atur = bo.pengaturan()
        for k, v in {"aktif": True, "berikutnya": timezone.now() - datetime.timedelta(minutes=1), **kwargs}.items():
            setattr(atur, k, v)
        atur.save()
        return atur

    def _otomatis_lokal(self):
        return sorted(p.name for p in Path(self.tmp.name, "backup").glob("backup-*-otomatis.zip"))

    def _isi_lama(self, n):
        """n older automatic backups already in the folder."""
        folder = Path(self.tmp.name) / "backup"
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(n):
            (folder / f"backup-2026010{i + 1}-010000-otomatis.zip").write_bytes(b"lama")


class JalankanLokalTests(_Dasar):
    def test_due_run_makes_a_zip_and_keeps_only_the_newest(self):
        self._isi_lama(3)
        (Path(self.tmp.name) / "backup" / "backup-20250101-010000-lengkap.zip").write_bytes(b"manual")
        self._atur(tujuan="lokal", simpan=2)
        riwayat = bo.jalankan_bila_waktunya()
        self.assertTrue(riwayat.berhasil, riwayat.pesan)
        lokal = self._otomatis_lokal()
        self.assertEqual(len(lokal), 2)
        self.assertEqual(lokal[0], "backup-20260103-010000-otomatis.zip")
        self.assertEqual(lokal[1], riwayat.nama_berkas)
        # A backup made by hand is never thinned.
        self.assertTrue((Path(self.tmp.name) / "backup" / "backup-20250101-010000-lengkap.zip").exists())
        with zipfile.ZipFile(Path(self.tmp.name) / "backup" / riwayat.nama_berkas) as z:
            self.assertIn("media/kendaraan/a.jpg", z.namelist())
        self.assertGreater(riwayat.ukuran, 0)
        self.assertIsNone(bo.pengaturan().sedang_jalan_sejak)
        # Listed (and restorable) on the Backup tab like any other.
        self.assertIn(riwayat.nama_berkas, [b["nama"] for b in backup.daftar()])

    def test_nothing_due_does_nothing(self):
        self._atur(berikutnya=timezone.now() + datetime.timedelta(hours=1))
        self.assertIsNone(bo.jalankan_bila_waktunya())
        self.assertEqual(self._otomatis_lokal(), [])

    def test_a_failure_is_recorded_and_the_lock_released(self):
        self._atur(tujuan="lokal")
        with mock.patch("accounts.backup.buat", side_effect=OSError("disk penuh")):
            riwayat = bo.jalankan_bila_waktunya()
        self.assertFalse(riwayat.berhasil)
        self.assertIn("disk penuh", riwayat.pesan)
        self.assertIsNone(bo.pengaturan().sedang_jalan_sejak)

    def test_history_is_capped(self):
        for _ in range(bo.SIMPAN_RIWAYAT + 3):
            RiwayatBackupOtomatis.objects.create(berhasil=True)
        self._atur(tujuan="lokal")
        bo.jalankan_bila_waktunya()
        self.assertEqual(RiwayatBackupOtomatis.objects.count(), bo.SIMPAN_RIWAYAT)

    def test_management_command_runs_once(self):
        self._atur(tujuan="lokal")
        call_command("backup_otomatis", verbosity=0)
        self.assertEqual(len(self._otomatis_lokal()), 1)
        self.assertIsNotNone(bo.pengaturan().penjadwal_terakhir)


class JalankanWebDavTests(_Dasar):
    def setUp(self):
        super().setUp()
        _DavPalsu.berkas, _DavPalsu.folder = {}, {"/remote.php/dav/files/budi"}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _DavPalsu)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/remote.php/dav/files/budi/"

    def test_copy_goes_to_nextcloud_and_old_ones_are_removed_there(self):
        jalur = "/remote.php/dav/files/budi/Backup Harwat"
        _DavPalsu.folder.add(jalur)
        for i in range(3):
            nama = f"backup-2026010{i + 1}-010000-otomatis.zip"
            _DavPalsu.berkas[f"{jalur}/{nama}"] = b"lama"
            RiwayatBackupOtomatis.objects.create(berhasil=True, tujuan="webdav", nama_berkas=nama)  # sent from here
        _DavPalsu.berkas[f"{jalur}/catatan.txt"] = b"punya orang"
        self._atur(tujuan="webdav", simpan=2, folder="Backup Harwat", webdav_url=self.url, webdav_user="budi",
                   webdav_sandi=bo.enkripsi("app-pass"))
        riwayat = bo.jalankan_bila_waktunya()
        self.assertTrue(riwayat.berhasil, riwayat.pesan)
        self.assertEqual(sorted(_DavPalsu.berkas), [
            f"{jalur}/backup-20260103-010000-otomatis.zip",
            f"{jalur}/{riwayat.nama_berkas}",
            f"{jalur}/catatan.txt",
        ])
        self.assertTrue(_DavPalsu.berkas[f"{jalur}/{riwayat.nama_berkas}"].startswith(b"PK"))

    def test_folder_is_made_when_missing(self):
        self._atur(tujuan="webdav", folder="a/b", webdav_url=self.url, webdav_user="budi", webdav_sandi=bo.enkripsi("app-pass"))
        riwayat = bo.jalankan_bila_waktunya()
        self.assertTrue(riwayat.berhasil, riwayat.pesan)
        self.assertIn("/remote.php/dav/files/budi/a/b", _DavPalsu.folder)

    def test_wrong_password_fails_but_the_local_copy_stays(self):
        self._atur(tujuan="webdav", webdav_url=self.url, webdav_user="budi", webdav_sandi=bo.enkripsi("salah"))
        riwayat = bo.jalankan_bila_waktunya()
        self.assertFalse(riwayat.berhasil)
        self.assertIn("401", riwayat.pesan)
        self.assertEqual(self._otomatis_lokal(), [riwayat.nama_berkas])

    def test_connection_test(self):
        atur = self._atur(tujuan="webdav", webdav_url=self.url, webdav_user="budi", webdav_sandi=bo.enkripsi("app-pass"))
        bo.tujuan_dari(atur).uji()
        self.assertEqual([p for p in _DavPalsu.berkas], [])  # the test file is removed again
        atur.webdav_sandi = bo.enkripsi("salah")
        with self.assertRaises(bo.GagalKirim):
            bo.tujuan_dari(atur).uji()


class JalankanS3Tests(_Dasar):
    def test_copy_goes_to_the_bucket_and_old_ones_are_removed_there(self):
        klien = mock.MagicMock()
        kunci = [f"harwat/backup-2026010{i + 1}-010000-otomatis.zip" for i in range(3)] + ["harwat/lain.txt", "harwat/sub/x.zip"]
        for i in range(3):
            RiwayatBackupOtomatis.objects.create(berhasil=True, tujuan="s3", nama_berkas=f"backup-2026010{i + 1}-010000-otomatis.zip")
        klien.upload_file.side_effect = lambda berkas, bucket, key: kunci.append(key)
        klien.get_paginator.return_value.paginate.side_effect = lambda **kw: [{"Contents": [{"Key": k} for k in kunci]}]
        self._atur(tujuan="s3", simpan=2, folder="harwat", s3_endpoint="https://s3.contoh.id", s3_bucket="cadangan",
                   s3_region="id-1", s3_access_key="AK", s3_secret=bo.enkripsi("SK"))
        with mock.patch("boto3.client", return_value=klien) as buat_klien:
            riwayat = bo.jalankan_bila_waktunya()
        self.assertTrue(riwayat.berhasil, riwayat.pesan)
        args, kwargs = buat_klien.call_args
        self.assertEqual(kwargs["endpoint_url"], "https://s3.contoh.id")
        self.assertEqual(kwargs["aws_secret_access_key"], "SK")
        klien.upload_file.assert_called_once()
        self.assertEqual(klien.upload_file.call_args.args[1:], ("cadangan", f"harwat/{riwayat.nama_berkas}"))
        dihapus = sorted(c.kwargs["Key"] for c in klien.delete_object.call_args_list)
        self.assertEqual(dihapus, ["harwat/backup-20260101-010000-otomatis.zip", "harwat/backup-20260102-010000-otomatis.zip"])


class MenuBackupOtomatisTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        self.url = reverse("accounts:backup")

    def _form(self, **kwargs):
        data = {"aktif": "on", "frekuensi": "harian", "jam": "2", "hari": "0", "simpan": "7", "tujuan": "webdav",
                "folder": "Backup Harwat", "webdav_url": "https://cloud.contoh.id/remote.php/dav/files/budi/",
                "webdav_user": "budi", "webdav_sandi_baru": "app-pass"}
        data.update(kwargs)
        return data

    def test_two_tabs(self):
        biasa = self.client.get(self.url)
        self.assertContains(biasa, "Buat Backup")
        self.assertContains(biasa, "?tab=otomatis")
        otomatis = self.client.get(self.url, {"tab": "otomatis"})
        self.assertContains(otomatis, 'name="webdav_url"')
        self.assertNotContains(otomatis, 'name="berkas"')  # the Backup tab's upload
        self.assertContains(biasa, 'name="berkas"')

    def test_superuser_only(self):
        admin = User.objects.create_user(username="pusat", password="rahasia-123")
        admin.groups.add(Group.objects.get(name="Admin"))
        self.client.login(username="pusat", password="rahasia-123")
        self.assertNotEqual(self.client.get(self.url, {"tab": "otomatis"}).status_code, 200)
        self.client.post(reverse("accounts:backup_otomatis"), self._form())
        self.assertFalse(bo.pengaturan().aktif)
        self.client.post(reverse("accounts:backup_otomatis_jalankan"))
        self.assertFalse(bo.pengaturan().minta_jalan)

    def test_save_encrypts_and_keeps_the_password_when_left_blank(self):
        respon = self.client.post(reverse("accounts:backup_otomatis"), self._form())
        self.assertRedirects(respon, self.url + "?tab=otomatis")
        atur = bo.pengaturan()
        self.assertTrue(atur.aktif)
        self.assertNotIn("app-pass", atur.webdav_sandi)
        self.assertEqual(bo.dekripsi(atur.webdav_sandi), "app-pass")
        self.assertIsNotNone(atur.berikutnya)
        self.client.post(reverse("accounts:backup_otomatis"), self._form(webdav_sandi_baru="", jam="5"))
        atur.refresh_from_db()
        self.assertEqual(atur.jam, 5)
        self.assertEqual(bo.dekripsi(atur.webdav_sandi), "app-pass")
        # Never sent back to the page.
        self.assertNotContains(self.client.get(self.url, {"tab": "otomatis"}), "app-pass")

    def test_missing_destination_details_are_refused(self):
        respon = self.client.post(reverse("accounts:backup_otomatis"), self._form(webdav_url="", webdav_sandi_baru=""))
        self.assertEqual(respon.status_code, 200)
        self.assertContains(respon, "Wajib diisi")
        self.assertFalse(bo.pengaturan().aktif)
        respon = self.client.post(reverse("accounts:backup_otomatis"), self._form(tujuan="s3"))
        self.assertContains(respon, "Wajib diisi")

    def test_run_now_asks_the_scheduler(self):
        respon = self.client.post(reverse("accounts:backup_otomatis_jalankan"))
        self.assertRedirects(respon, self.url + "?tab=otomatis")
        self.assertTrue(bo.pengaturan().minta_jalan)

    def test_connection_test_reports_the_result(self):
        self.client.post(reverse("accounts:backup_otomatis"), self._form())
        with mock.patch("accounts.backup_otomatis.WebDav.uji", side_effect=bo.GagalKirim("HTTP 401: Unauthorized")):
            respon = self.client.post(reverse("accounts:backup_otomatis_uji"), follow=True)
        self.assertContains(respon, "HTTP 401")
        with mock.patch("accounts.backup_otomatis.WebDav.uji"):
            respon = self.client.post(reverse("accounts:backup_otomatis_uji"), follow=True)
        self.assertContains(respon, "Koneksi berhasil")

    def test_history_and_scheduler_state_are_shown(self):
        RiwayatBackupOtomatis.objects.create(berhasil=False, pesan="HTTP 507: Insufficient Storage", tujuan="webdav")
        halaman = self.client.get(self.url, {"tab": "otomatis"})
        self.assertContains(halaman, "HTTP 507")
        self.assertContains(halaman, "Penjadwal belum berjalan")
        BackupOtomatis.objects.filter(pk=bo.pengaturan().pk).update(penjadwal_terakhir=timezone.now())
        self.assertNotContains(self.client.get(self.url, {"tab": "otomatis"}), "Penjadwal belum berjalan")
