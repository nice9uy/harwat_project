"""Backups that can be trusted: made whole or not at all, and restorable on
another server, from another version, without losing or locking anything."""
import json
import tempfile
import threading
import zipfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import Group, Permission, User
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import backup, backup_otomatis as bo, keamanan, roles, vpn_utils
from accounts.models import BackupOtomatis, Pemeliharaan, RiwayatBackupOtomatis, VpnPeer
from fleet.models import Vehicle

AKAR = Path(__file__).resolve().parent.parent


class _Dasar(TransactionTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "backup"
        ganti = override_settings(BACKUP_DIR=self.folder, MEDIA_ROOT=Path(tmp.name) / "media")
        ganti.enable()
        self.addCleanup(ganti.disable)
        # The wait for the other processes to notice the maintenance mode.
        jeda = mock.patch.object(backup, "JEDA_TUTUP", 0, create=True)
        jeda.start()
        self.addCleanup(jeda.stop)
        keamanan.segarkan_blokir()
        keamanan.lupakan_pemeliharaan()
        self.addCleanup(keamanan.lupakan_pemeliharaan)
        User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")

    def _json(self, jenis="lengkap"):
        """A backup as production (PostgreSQL) makes it: a JSON dump."""
        with mock.patch.object(backup, "_salin_database", backup._dump_json):
            return backup.buat(jenis)

    def _ubah(self, berkas, nama, ubah):
        """Rewrite the member ``nama`` of the zip (``ubah`` returns None: drop it)."""
        with zipfile.ZipFile(berkas) as z:
            isi = {n: z.read(n) for n in z.namelist()}
        baru = ubah(json.loads(isi[nama]))
        if baru is None:
            del isi[nama]
        else:
            isi[nama] = json.dumps(baru).encode()
        with zipfile.ZipFile(berkas, "w") as z:
            for n, b in isi.items():
                z.writestr(n, b)

    def _pulihkan(self, berkas, **kwargs):
        return self.client.post(
            reverse("accounts:backup_pulihkan", args=[berkas.name]), {"konfirmasi": backup.KATA_PULIHKAN}, **kwargs,
        )


class ServerLainTests(_Dasar):
    """Permissions get other ids on a server that was migrated in other steps."""

    def _acak_izin(self):
        izin = list(Permission.objects.order_by("pk"))
        awal = max(p.pk for p in izin) + 1000
        for i, p in enumerate(izin):
            Permission.objects.filter(pk=p.pk).update(id=awal - i)

    def test_a_backup_is_restored_where_permissions_have_other_ids(self):
        grup = Group.objects.create(name="Khusus")
        grup.permissions.add(Permission.objects.get(codename="add_vehicle"))
        Vehicle.objects.create(nopol="B 1 SL", merek="Uji")
        berkas = self._json()
        grup.delete()
        Vehicle.objects.all().delete()
        self._acak_izin()
        backup.pulihkan(berkas)
        self.assertEqual(Vehicle.objects.get().nopol, "B 1 SL")
        self.assertEqual(Group.objects.get(name="Khusus").permissions.get().codename, "add_vehicle")

    def test_so_is_one_made_before_permissions_were_left_out(self):
        self.folder.mkdir(parents=True)
        dump = self.folder / "database.json"
        with open(dump, "w", encoding="utf-8") as f:
            call_command("dumpdata", "--natural-foreign", "--exclude", "contenttypes", "--exclude", "sessions", stdout=f)
        lama = self.folder / "backup-20260101-000000-lengkap.zip"
        with zipfile.ZipFile(lama, "w") as z:
            z.write(dump, "database.json")
        self._acak_izin()
        backup.pulihkan(lama)
        self.assertEqual(User.objects.get().username, "root")


class VersiTests(_Dasar):
    def test_one_from_before_a_change_of_the_data_is_refused(self):
        berkas = self._json()
        self._ubah(berkas, "versi.json", lambda v: {
            **v, "migrasi": [m for m in v["migrasi"] if m != ["accounts", "0068_pimpinan_ketua_tim"]],
        })
        Vehicle.objects.create(nopol="B 2 SL", merek="Uji")
        with self.assertRaisesRegex(backup.BackupTidakCocok, "0068_pimpinan_ketua_tim") as tolak:
            backup.pulihkan(berkas)
        # Not on this server: its database holds that change as done already,
        # so it would never be made to the restored data.
        self.assertIn("server lain yang databasenya kosong", str(tolak.exception))
        self.assertIn("Jangan memasang versi lama di server ini", str(tolak.exception))
        self.assertTrue(Vehicle.objects.filter(nopol="B 2 SL").exists())

    def test_one_from_before_a_mere_new_column_is_restored(self):
        berkas = self._json()
        self._ubah(berkas, "versi.json", lambda v: {
            **v, "migrasi": [m for m in v["migrasi"] if m != ["accounts", "0080_kehadiran_keluar"]],
        })
        backup.pulihkan(berkas)
        self.assertEqual(User.objects.get().username, "root")

    def test_one_from_a_newer_version_is_refused(self):
        berkas = self._json()
        self._ubah(berkas, "versi.json", lambda v: {**v, "migrasi": [*v["migrasi"], ["accounts", "9999_nanti"]]})
        with self.assertRaisesRegex(backup.BackupTidakCocok, "lebih baru"):
            backup.pulihkan(berkas)

    @override_settings()
    def test_a_newer_sqlite_copy_is_refused_too(self):
        if connection.vendor != "sqlite":
            self.skipTest("SQLite only")
        MigrationRecorder(connection).record_applied("accounts", "9999_nanti")
        try:
            berkas = backup.buat("database")
        finally:
            MigrationRecorder(connection).record_unapplied("accounts", "9999_nanti")
        with self.assertRaisesRegex(backup.BackupTidakCocok, "lebih baru"):
            backup.pulihkan(berkas)

    def test_a_database_only_dump_carries_its_version(self):
        Vehicle.objects.create(nopol="B 3 SL", merek="Uji")
        berkas = self._json("database")
        self.assertRegex(berkas.name, r"-database\.zip$")
        with zipfile.ZipFile(berkas) as z:
            self.assertEqual(sorted(z.namelist()), ["database.json", "versi.json"])
        Vehicle.objects.all().delete()
        backup.pulihkan(berkas)
        self.assertEqual(Vehicle.objects.get().nopol, "B 3 SL")

    def test_the_dialog_warns_of_one_without_a_version(self):
        berkas = self._json()
        url = reverse("accounts:backup_pulihkan", args=[berkas.name])
        self.assertNotContains(self.client.get(url), "versi aplikasinya")
        self._ubah(berkas, "versi.json", lambda v: None)
        self.assertContains(self.client.get(url), "versi aplikasinya")


class BuatUtuhTests(_Dasar):
    def _foto_hilang(self):
        """Two photos, one deleted by someone after the list was made."""
        for nama in ("kendaraan/a.jpg", "kendaraan/b.jpg"):
            default_storage.save(nama, ContentFile(b"foto"))
        semua = backup._semua_media()
        default_storage.delete("kendaraan/b.jpg")
        return mock.patch.object(backup, "_semua_media", return_value=semua)

    def test_a_photo_deleted_meanwhile_is_skipped_and_told(self):
        with self._foto_hilang():
            jawaban = self.client.post(reverse("accounts:backup_buat"), follow=True)
        (b,) = backup.daftar()
        with zipfile.ZipFile(self.folder / b["nama"]) as z:
            self.assertIn("media/kendaraan/a.jpg", z.namelist())
            self.assertNotIn("media/kendaraan/b.jpg", z.namelist())
        self.assertContains(jawaban, "1 foto dilewati")

    def test_backup_otomatis_goes_on_too(self):
        bo.pengaturan()
        BackupOtomatis.objects.update(minta_jalan=True)
        with self._foto_hilang():
            riwayat = bo.jalankan_bila_waktunya()
        self.assertTrue(riwayat.berhasil, riwayat.pesan)
        self.assertIn("1 foto dilewati", riwayat.pesan)

    def test_it_is_listed_only_when_it_is_whole(self):
        terlihat = []

        def media():
            terlihat.append([b["nama"] for b in backup.daftar()])
            return []

        with mock.patch.object(backup, "_semua_media", media):
            berkas = backup.buat("lengkap")
        self.assertEqual(terlihat, [[]])
        self.assertEqual([p.name for p in self.folder.iterdir()], [berkas.name])

    def test_what_a_killed_backup_left_is_cleared_later(self):
        import os

        self.folder.mkdir(parents=True)
        lama, baru = self.folder / ".buat-lama", self.folder / ".buat-baru"
        for f in (lama, baru):
            f.mkdir()
            (f / "x.zip").write_bytes(b"PK")
        kemarin = timezone.now().timestamp() - 2 * 24 * 3600
        os.utime(lama, (kemarin, kemarin))
        backup.buat("database")
        self.assertFalse(lama.exists())
        self.assertTrue(baru.exists())  # may still be under way

    def test_two_that_end_at_the_same_moment_get_names_of_their_own(self):
        self.folder.mkdir(parents=True)
        siap, hasil = threading.Barrier(8), []

        def simpan(i):
            sementara = self.folder / f".uji-{i}.zip"
            sementara.write_text(str(i))
            siap.wait()
            hasil.append(backup._beri_nama(sementara, "lengkap"))

        utas = [threading.Thread(target=simpan, args=(i,)) for i in range(8)]
        [t.start() for t in utas]
        [t.join() for t in utas]
        self.assertEqual(len(set(hasil)), 8)
        self.assertEqual({p.read_text() for p in hasil}, {str(i) for i in range(8)})
        self.assertEqual(len(list(self.folder.iterdir())), 8)


class PulihkanTests(_Dasar):
    def test_the_vpn_config_is_written_once(self):
        for i in range(5):
            VpnPeer.objects.create(user=User.objects.create_user(f"a{i}"), peer_name="p", public_key="k", private_key="k")
        berkas = self._json()
        with mock.patch.object(vpn_utils, "tulis_server_conf") as tulis:
            backup.pulihkan(berkas)
        self.assertEqual(VpnPeer.objects.count(), 5)
        self.assertEqual(tulis.call_count, 1)

    def test_backup_otomatis_is_not_left_running(self):
        bo.pengaturan()
        BackupOtomatis.objects.update(minta_jalan=True)
        with mock.patch.object(backup, "_salin_database", backup._dump_json):
            riwayat = bo.jalankan_bila_waktunya()
        backup.pulihkan(self.folder / riwayat.nama_berkas)
        self.assertIsNone(bo.pengaturan().sedang_jalan_sejak)
        self.assertFalse(RiwayatBackupOtomatis.objects.filter(berhasil=None).exists())
        BackupOtomatis.objects.update(minta_jalan=True)
        self.assertIsNotNone(bo.klaim())

    def test_the_app_is_closed_to_others_meanwhile(self):
        berkas = self._json()
        User.objects.create_user(username="biasa", password="rahasia-123").groups.add(
            Group.objects.get_or_create(name=roles.GROUP_NAMES[roles.KETUA_TIM])[0])
        lain = self.client_class()
        lain.login(username="biasa", password="rahasia-123")
        status, asli_buat, asli_pulih = [], backup.buat, backup.pulihkan

        def lihat(asli):
            def fungsi(*args, **kwargs):
                status.append(lain.get(reverse("accounts:info_profile")).status_code)
                return asli(*args, **kwargs)
            return fungsi

        with mock.patch.object(backup, "buat", lihat(asli_buat)), mock.patch.object(backup, "pulihkan", lihat(asli_pulih)):
            jawaban = self._pulihkan(berkas, follow=True)
        self.assertContains(jawaban, "Data dipulihkan dari")
        self.assertEqual(status, [503, 503])
        self.assertIsNone(keamanan.pemeliharaan())

    def test_the_maintenance_mode_of_before_is_put_back(self):
        berkas = self._json()  # made while it was off
        Pemeliharaan.objects.create(aktif=True, pesan="Pindah server")
        keamanan.lupakan_pemeliharaan()
        self._pulihkan(berkas)
        self.assertEqual(keamanan.pemeliharaan().pesan, "Pindah server")
        # The safety copy was made while the app was closed: undoing with it opens the app again.
        Pemeliharaan.objects.all().delete()
        keamanan.lupakan_pemeliharaan()
        pengaman = next(b["nama"] for b in backup.daftar() if b["nama"] != berkas.name)
        self._pulihkan(self.folder / pengaman)
        self.assertIsNone(keamanan.pemeliharaan())

    def test_a_safety_copy_restored_from_the_shell_leaves_the_app_open(self):
        Pemeliharaan.objects.create(aktif=True)
        berkas = self._json()
        backup.pulihkan(berkas)
        self.assertIsNone(keamanan.pemeliharaan())

    def test_a_failed_restore_opens_the_app_again(self):
        berkas = self._json()
        with mock.patch.object(backup, "pulihkan", side_effect=RuntimeError("putus")):
            jawaban = self._pulihkan(berkas, follow=True)
        self.assertContains(jawaban, "Pemulihan gagal")
        self.assertIsNone(keamanan.pemeliharaan())

    def test_a_second_restore_waits_its_turn(self):
        berkas = self._json()
        with backup._kunci_pulih() as dapat:
            self.assertTrue(dapat)
            jawaban = self._pulihkan(berkas, follow=True)
        self.assertContains(jawaban, "sedang berjalan")
        self.assertEqual(len(backup.daftar()), 1)  # no safety copy: nothing was begun
        self.assertContains(self._pulihkan(berkas, follow=True), "Data dipulihkan dari")


class BatasUnggahTests(_Dasar):
    def test_the_page_says_the_limit_that_counts(self):
        with override_settings(BOLT_MAX_UPLOAD_SIZE=200 * 1024 * 1024):
            self.assertContains(self.client.get(reverse("accounts:backup")), "200")
            self.assertContains(self.client.get(reverse("accounts:backup")), "podman cp")
        with override_settings(BOLT_MAX_UPLOAD_SIZE=10):
            jawaban = self.client.post(
                reverse("accounts:backup_unggah"), {"berkas": SimpleUploadedFile("b.zip", b"x" * 11)}, follow=True)
        self.assertContains(jawaban, "File backup terlalu besar")

    def test_a_full_disk_is_told(self):
        with mock.patch.object(backup, "_beri_nama", side_effect=OSError("disk penuh")):
            sah = self.folder / "s.zip"
            self.folder.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(sah, "w") as z:
                z.writestr("database.json", "[]")
            isi = sah.read_bytes()
            sah.unlink()
            jawaban = self.client.post(
                reverse("accounts:backup_unggah"), {"berkas": SimpleUploadedFile("b.zip", isi)}, follow=True)
        self.assertContains(jawaban, "disk penuh")
        self.assertEqual(list(self.folder.iterdir()), [])


class PemasanganTests(SimpleTestCase):
    """What the deployment files must keep saying."""

    def test_nginx_waits_for_a_long_backup(self):
        blok = (AKAR / "podman" / "nginx.conf").read_text().split("location /backup/ {")[1].split("}")[0]
        self.assertIn("proxy_read_timeout 1h;", blok)
        self.assertIn("X-Real-IP $ip_klien", blok)
        self.assertIn("proxy_timeout 1h;", (AKAR / "prod.sh").read_text())

    def test_a_redeploy_fills_only_an_empty_satuan(self):
        self.assertIn("manage.py impor_satuan --bila-kosong", (AKAR / "prod.sh").read_text())
