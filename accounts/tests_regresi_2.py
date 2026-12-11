"""Regression tests for the second review (Log Error, Backup Otomatis, Analisis Armada)."""
import datetime
import logging
import sys
import threading
from unittest import mock

from django.db import connections
from django.test import TestCase
from django.utils import timezone

from accounts import analisis, backup_otomatis as bo, log_error
from accounts.models import BackupOtomatis, LogError, RiwayatBackupOtomatis


class SimpanPengaturanTidakMenimpaPenjadwalTests(TestCase):
    """Saving the settings must not undo what the scheduler (or Jalankan
    Sekarang) wrote meanwhile: the form saves its own fields only."""

    def test_running_lock_and_run_now_survive_a_save(self):
        atur = bo.pengaturan()
        form = bo.BackupOtomatisForm(
            {"frekuensi": "harian", "jam": "3", "hari": "0", "simpan": "5", "tujuan": "lokal", "folder": "x"}, instance=atur,
        )
        sejak = timezone.now()
        BackupOtomatis.objects.filter(pk=atur.pk).update(sedang_jalan_sejak=sejak, minta_jalan=True, penjadwal_terakhir=sejak)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        atur.refresh_from_db()
        self.assertEqual(atur.sedang_jalan_sejak, sejak)
        self.assertTrue(atur.minta_jalan)
        self.assertEqual(atur.penjadwal_terakhir, sejak)
        self.assertEqual((atur.jam, atur.simpan), (3, 5))


def _record():
    try:
        raise RuntimeError("x")
    except RuntimeError:
        return logging.LogRecord("django.request", logging.ERROR, "", 0, "m", None, sys.exc_info())


class LogErrorKoneksiTests(TestCase):
    # The test database is SQLite in memory, whose close() Django ignores (it
    # would drop the database): so whether it is asked to close is checked.

    def _tutup(self):
        return mock.patch.object(type(connections["default"]), "close", autospec=True)

    def test_a_connection_it_opened_in_a_worker_thread_is_closed(self):
        # Under ASGI Django makes the 500 page in a worker thread of its own.
        hasil = {}

        def kerja():
            hasil["sebelum"] = connections["default"].connection is not None
            with self._tutup() as tutup:
                log_error._simpan(_record())
            hasil["ditutup"] = tutup.call_count

        t = threading.Thread(target=kerja)
        t.start()
        t.join()
        self.assertEqual(hasil, {"sebelum": False, "ditutup": 1})

    def test_a_connection_already_in_use_is_left_open(self):
        connections["default"].ensure_connection()
        with self._tutup() as tutup:
            log_error._simpan(_record())
        tutup.assert_not_called()
        self.assertEqual(LogError.objects.count(), 1)


class LogErrorBatasTests(TestCase):
    def test_only_the_newest_are_kept(self):
        for i in range(5):
            LogError.objects.create(jenis=f"Lama{i}")
        with mock.patch.object(log_error, "SIMPAN_MAKS", 3), \
                mock.patch.object(log_error, "_hitung", log_error.BERSIHKAN_SETIAP - 1):
            log_error._simpan(_record())
        self.assertEqual(list(LogError.objects.order_by("-id").values_list("jenis", flat=True)), ["RuntimeError", "Lama4", "Lama3"])


class UjiKoneksiCepatTests(TestCase):
    def test_webdav_test_gives_up_quickly(self):
        dipakai = []

        def palsu(req, timeout=None):
            dipakai.append(timeout)
            raise OSError("tidak menjawab")

        atur = BackupOtomatis(tujuan="webdav", webdav_url="http://10.255.255.1/", webdav_user="u", folder="f")
        with mock.patch("accounts.backup_otomatis.urlopen", palsu), self.assertRaises(bo.GagalKirim):
            bo.tujuan_dari(atur, uji=True).uji()
        self.assertEqual(dipakai, [bo.BATAS_UJI])
        # A real backup upload keeps the long timeout.
        with mock.patch("accounts.backup_otomatis.urlopen", palsu), self.assertRaises(bo.GagalKirim):
            bo.tujuan_dari(atur).siapkan()
        self.assertEqual(dipakai[-1], bo.BATAS_WAKTU)

    def test_s3_test_gives_up_quickly(self):
        atur = BackupOtomatis(tujuan="s3", s3_bucket="b", s3_access_key="a")
        with mock.patch("boto3.client") as buat:
            bo.tujuan_dari(atur, uji=True)
        config = buat.call_args.kwargs["config"]
        self.assertEqual((config.connect_timeout, config.read_timeout), (bo.BATAS_UJI, bo.BATAS_UJI))
        self.assertEqual(config.retries["max_attempts"], 1)

    def test_the_button_uses_the_quick_one(self):
        from django.contrib.auth.models import User
        from django.urls import reverse

        User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        BackupOtomatis.objects.filter(pk=bo.pengaturan().pk).update(tujuan="webdav", webdav_url="http://x/", webdav_user="u")
        with mock.patch("accounts.backup_otomatis.tujuan_dari", wraps=bo.tujuan_dari) as tujuan, \
                mock.patch("accounts.backup_otomatis.WebDav.uji"):
            self.client.post(reverse("accounts:backup_otomatis_uji"))
        self.assertTrue(tujuan.call_args.kwargs.get("uji"))


class HapusMilikSendiriTests(TestCase):
    """At the destination only the backups this installation sent are thinned
    out: another server's in the same folder are left alone."""

    def test_unknown_automatic_backups_stay(self):
        for nama in ("backup-20260101-010000-otomatis.zip", "backup-20260102-010000-otomatis.zip"):
            RiwayatBackupOtomatis.objects.create(berhasil=True, tujuan="webdav", nama_berkas=nama)
        tujuan = mock.Mock()
        tujuan.daftar.return_value = [
            "backup-20260101-010000-otomatis.zip", "backup-20260102-010000-otomatis.zip",
            "backup-20260101-020000-otomatis.zip",  # another server's
            "backup-20260103-010000-otomatis.zip",  # this run's
        ]
        bo._rapikan(tujuan, 1, baru="backup-20260103-010000-otomatis.zip")
        dihapus = sorted(c.args[0] for c in tujuan.hapus.call_args_list)
        self.assertEqual(dihapus, ["backup-20260101-010000-otomatis.zip", "backup-20260102-010000-otomatis.zip"])


class CatatBerkalaTests(TestCase):
    def setUp(self):
        analisis._jam_dicatat = analisis._lengkap_hari = analisis._coba_lagi = None
        self.addCleanup(setattr, analisis, "_jam_dicatat", None)
        self.addCleanup(setattr, analisis, "_lengkap_hari", None)
        self.addCleanup(setattr, analisis, "_coba_lagi", None)

    def _jam(self, hari, jam, menit=0):
        return timezone.make_aware(datetime.datetime(2026, 12, hari, jam, menit))

    def test_hourly_record_daily_rebuild(self):
        with mock.patch.object(analisis, "lengkapi") as lengkapi, mock.patch.object(analisis, "catat_bulan_ini") as catat:
            for waktu in (self._jam(11, 9), self._jam(11, 9, 30), self._jam(11, 10, 1), self._jam(12, 0, 5)):
                analisis.catat_berkala(waktu)
        self.assertEqual(catat.call_count, 3)  # 09, 10 and 00 the next day
        self.assertEqual(lengkapi.call_count, 2)  # once a day

    def test_a_failure_waits_before_trying_again(self):
        with mock.patch.object(analisis, "lengkapi", side_effect=RuntimeError("berat")) as lengkapi, \
                mock.patch.object(analisis, "catat_bulan_ini"):
            with self.assertRaises(RuntimeError):
                analisis.catat_berkala(self._jam(11, 9))
            analisis.catat_berkala(self._jam(11, 9, 1))  # too soon: skipped
            self.assertEqual(lengkapi.call_count, 1)
            with self.assertRaises(RuntimeError):
                analisis.catat_berkala(self._jam(11, 9, 31))
            self.assertEqual(lengkapi.call_count, 2)
