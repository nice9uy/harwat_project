"""Regression tests for the bugs and race conditions found in the December
2026 review: each test fails on the code before its fix.

Races can't be run truly in parallel on the test database, so these tests
recreate the state a race leaves behind (a reservation still in flight, a
stale read, a check that passed just before the other request committed)
and check the code copes with it.
"""
import tempfile
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts import batas_login, roles
from accounts.models import (
    AkunPublik,
    Anggota,
    Laporan,
    PekerjaanAktif,
    PemeriksaanGolonganB,
    PemeriksaanGolonganBItem,
    Satuan,
)
from fleet.models import Vehicle

TINY_GIF = (
    b"GIF87a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\x00\x00\x00!\xf9\x04"
    b"\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


def _user(username, group=None, matra="", password="rahasia-123"):
    user = User.objects.create_user(username=username, password=password)
    if group:
        user.groups.add(Group.objects.get(name=group))
    if matra:
        AkunPublik.objects.filter(user=user).update(matra=matra)
    return User.objects.get(pk=user.pk)  # without the AkunPublik cached before the matra


def _biodata(user, satuan):
    return Laporan.objects.create(
        akun=user, nip=f"n-{user.pk}", nama=user.username.upper(), pangkat="P", jabatan="J",
        satuan=satuan, foto="laporan/x.gif",
    )


class BatasLoginRegresiTests(TestCase):
    def setUp(self):
        User.objects.create_user(username="budi", password="rahasia-123")
        self.url = reverse("accounts:login")

    def test_username_kosong_dari_gateway_container_tidak_error(self):
        # Shared proxy address and no username: no key is counted at all.
        response = self.client.post(self.url, {"username": "", "password": "x"}, HTTP_X_REAL_IP="10.88.0.1")
        self.assertEqual(response.status_code, 200)

    def test_percobaan_yang_sedang_jalan_ikut_dihitung(self):
        # BATAS_USERNAME attempts sent at once: each takes its place before the
        # password is checked, so the next one is refused even though none of
        # them has finished (failed) yet.
        request = self.client.request().wsgi_request
        request.META["HTTP_X_REAL_IP"] = "10.0.0.9"
        for _ in range(batas_login.BATAS_USERNAME):
            self.assertEqual(batas_login.mulai_percobaan(request, "budi"), 0)
        self.assertGreater(batas_login.mulai_percobaan(request, "budi"), 0)

    def test_login_berhasil_tidak_menghabiskan_jatah_ip(self):
        for _ in range(batas_login.BATAS_IP + 5):
            response = self.client.post(
                self.url, {"username": "budi", "password": "rahasia-123"}, HTTP_X_REAL_IP="10.0.0.7",
            )
            self.assertEqual(response.status_code, 302)
            self.client.logout()


class UbahKendaraanCakupanTests(TestCase):
    """Edit on a report row: only for a vehicle the editor's report shows."""

    def setUp(self):
        self.satuan = Satuan.objects.create(nama="S")
        self.ketua_a = _user("ketua_a", "Ketua Tim", "darat")
        node_a = Anggota.add_root(user=self.ketua_a)
        self.anggota_a = _user("anggota_a", "Tim Pemeriksaan", "darat")
        Anggota.objects.get(pk=node_a.pk).add_child(user=self.anggota_a)
        self.ketua_b = _user("ketua_b", "Ketua Tim", "darat")
        Anggota.add_root(user=self.ketua_b)
        self.lain = Vehicle.objects.create(nopol="B 9 LAIN", merek="Hino", ditambahkan_oleh=self.ketua_b)

    def _edit(self, vehicle):
        return self.client.get(reverse("fleet:vehicle_update", args=[vehicle.uuid]))

    def test_ketua_tim_tidak_bisa_ubah_kendaraan_tim_lain(self):
        self.client.login(username="ketua_a", password="rahasia-123")
        self.assertEqual(self._edit(self.lain).status_code, 404)
        response = self.client.post(reverse("fleet:vehicle_update", args=[self.lain.uuid]), {"nopol": "DIUBAH"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Vehicle.objects.get(pk=self.lain.pk).nopol, "B 9 LAIN")

    def test_ketua_tim_bisa_ubah_kendaraan_yang_ada_di_laporannya(self):
        ditambah = Vehicle.objects.create(nopol="B 1 A", merek="Hino", ditambahkan_oleh=self.anggota_a)
        # Added by someone else, inspected by the team: on its Laporan Pemeriksaan.
        diperiksa = Vehicle.objects.create(nopol="B 2 A", merek="Hino")
        PemeriksaanGolonganB.objects.create(
            pemeriksa=_biodata(self.anggota_a, self.satuan), vehicle=diperiksa,
            pembagian_kelas="1", eselon_reparasi="1", macam_pemeriksaan="tehnis",
        )
        self.client.login(username="ketua_a", password="rahasia-123")
        self.assertEqual(self._edit(ditambah).status_code, 200)
        self.assertEqual(self._edit(diperiksa).status_code, 200)

    def test_admin_matra_lain_tidak_bisa_ubah(self):
        _user("admin_laut", "Admin", "laut")
        self.client.login(username="admin_laut", password="rahasia-123")
        self.assertEqual(self._edit(self.lain).status_code, 404)

    def test_superuser_tetap_bisa_ubah_semua(self):
        User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        self.assertEqual(self._edit(self.lain).status_code, 200)


class PekerjaanAktifUnikTests(TestCase):
    def setUp(self):
        self.user = _user("tim1", "Tim Perbaikan")
        self.vehicle = Vehicle.objects.create(nopol="B 1 X", merek="H")

    def test_satu_perbaikan_per_kendaraan(self):
        PekerjaanAktif.objects.create(user=self.user, jenis="perbaikan", vehicle=self.vehicle)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PekerjaanAktif.objects.create(user=self.user, jenis="perbaikan", vehicle=self.vehicle)

    def test_satu_penambahan_tanpa_kendaraan(self):
        PekerjaanAktif.objects.create(user=self.user, jenis="penambahan", keterangan="Motor")
        with self.assertRaises(IntegrityError), transaction.atomic():
            PekerjaanAktif.objects.create(user=self.user, jenis="penambahan", keterangan="Motor")

    def test_mulai_berulang_tetap_satu_baris(self):
        from accounts import status
        status.mulai(self.user, "perbaikan", self.vehicle)
        status.mulai(self.user, "perbaikan", self.vehicle)
        self.assertEqual(PekerjaanAktif.objects.count(), 1)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class PemeriksaanGandaTests(TestCase):
    def setUp(self):
        self.user = _user("pemeriksa", "Tim Pemeriksaan")
        ketua = Anggota.add_root(user=_user("ketua", "Ketua Tim"))
        Anggota.objects.get(pk=ketua.pk).add_child(user=self.user)
        self.satuan = Satuan.objects.create(nama="Yonif")
        _biodata(self.user, self.satuan)
        self.vehicle = Vehicle.objects.create(nopol="B 5 G", merek="Hino", group_kendaraan="B")
        self.client.login(username="pemeriksa", password="rahasia-123")

    def _kirim(self):
        self.client.get(reverse("accounts:pemeriksaan"))
        data = {
            "captcha": self.client.session["laporan_captcha"],
            "vehicle": self.vehicle.uuid, "pembagian_kelas": "2", "eselon_reparasi": "3",
            "macam_pemeriksaan": "tehnis", "kesatuan": self.satuan.pk, "kesimpulan": "siap_pakai",
            "alat_1_foto": SimpleUploadedFile("a.gif", TINY_GIF, content_type="image/gif"),
        }
        for nomor in range(1, 41):
            data[f"alat_{nomor}_kondisi"] = "B"
        return self.client.post(reverse("accounts:pemeriksaan"), data)

    def test_simpan_dua_kali_hanya_satu_pemeriksaan(self):
        # The second send carries a captcha that was still valid when it left
        # (both read the session before either saved).
        self.assertRedirects(self._kirim(), reverse("accounts:pemeriksaan"))
        self.assertRedirects(self._kirim(), reverse("accounts:pemeriksaan"))
        self.assertEqual(PemeriksaanGolonganB.objects.count(), 1)
        self.assertEqual(PemeriksaanGolonganBItem.objects.count(), 40)


class AktifkanIdempotenTests(TestCase):
    def setUp(self):
        self.ketua = _user("ketua", "Ketua Tim")
        node = Anggota.add_root(user=self.ketua)
        self.anggota = _user("anggota", "Tim Pemeriksaan")
        Anggota.objects.get(pk=node.pk).add_child(user=self.anggota)

    def test_nonaktifkan_dua_kali_tetap_nonaktif(self):
        self.client.login(username="ketua", password="rahasia-123")
        url = reverse("accounts:anggota_tim_aktif", args=[self.anggota.publik.uuid])
        self.client.post(url, {"aktif": "0"})
        self.client.post(url, {"aktif": "0"})
        self.assertFalse(User.objects.get(pk=self.anggota.pk).is_active)

    def test_aktivasi_ketua_tim_dua_kali_tetap_aktif(self):
        User.objects.create_superuser(username="root", password="rahasia-123")
        User.objects.filter(pk=self.ketua.pk).update(is_active=False)
        self.client.login(username="root", password="rahasia-123")
        url = reverse("accounts:aktivasi_ketua_tim_ubah", args=[self.ketua.publik.uuid])
        self.client.post(url, {"aktif": "1"})
        self.client.post(url, {"aktif": "1"})
        self.assertTrue(User.objects.get(pk=self.ketua.pk).is_active)

    def test_konfirmasi_mengirim_status_tujuan(self):
        self.client.login(username="ketua", password="rahasia-123")
        url = reverse("accounts:anggota_tim_aktif", args=[self.anggota.publik.uuid])
        self.assertContains(self.client.get(url), 'name="aktif" value="0"')


class KetuaTimBaruBersamaanTests(TestCase):
    def test_path_root_bentrok_dicoba_lagi(self):
        from accounts.forms import terapkan_keanggotaan

        Anggota.add_root(user=_user("lama", "Ketua Tim"))
        baru = _user("baru")
        pengelola = type(Anggota.objects)
        asli = pengelola.get_last_root_node
        # The first read misses the root another sign-up just added, so the
        # path it picks is taken.
        basi = [True]

        def akar_terakhir(self):
            return None if basi and basi.pop() else asli(self)

        with mock.patch.object(pengelola, "get_last_root_node", akar_terakhir):
            terapkan_keanggotaan(baru, roles.KETUA_TIM)
        self.assertTrue(Anggota.objects.filter(user=baru, depth=1).exists())
        self.assertEqual(Anggota.get_root_nodes().count(), 2)


class KendaraanBersamaanTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")

    def test_nopol_kembar_dari_kiriman_bersamaan_bukan_500(self):
        from fleet.forms import VehicleForm

        Vehicle.objects.create(nopol="B 1 SAMA", merek="Hino")
        # Both sends passed the unique check before either was saved.
        fotos = [SimpleUploadedFile(f"{i}.gif", TINY_GIF, content_type="image/gif") for i in range(4)]
        with mock.patch.object(VehicleForm, "validate_unique", lambda self: None), \
                override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            response = self.client.post(reverse("fleet:vehicle_create"), {
                "nopol": "B 1 SAMA", "merek": "Hino", "kepemilikan": "organik", "foto": fotos,
            })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "sudah")
        self.assertEqual(Vehicle.objects.filter(nopol="B 1 SAMA").count(), 1)

    def test_hapus_kendaraan_yang_baru_diperiksa_bukan_500(self):
        from accounts import captcha_hapus  # noqa: F401  (the delete needs its code)

        vehicle = Vehicle.objects.create(nopol="B 2 HAPUS", merek="Hino")
        PemeriksaanGolonganB.objects.create(
            pemeriksa=_biodata(User.objects.get(username="root"), Satuan.objects.create(nama="S")),
            vehicle=vehicle, pembagian_kelas="1", eselon_reparasi="1", macam_pemeriksaan="tehnis",
        )
        self.client.get(reverse("fleet:vehicle_delete_confirm", args=[vehicle.uuid]))
        kode = self.client.session[f"captcha_hapus:kendaraan:{vehicle.uuid}"]
        # The inspection arrived after the delete checked for one.
        with mock.patch("accounts.golongan.GOLONGAN", {}):
            response = self.client.post(reverse("fleet:vehicle_delete", args=[vehicle.uuid]), {"captcha": kode})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Vehicle.objects.filter(pk=vehicle.pk).exists())


class QueryPerRequestTests(TestCase):
    def test_grup_user_dibaca_sekali_per_request(self):
        _user("adm", "Admin", "darat")
        self.client.login(username="adm", password="rahasia-123")
        from accounts import keamanan
        keamanan._muat_blokir()
        keamanan.pemeliharaan()
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.client.get(reverse("accounts:info_profile")).status_code, 200)
        grup = [q for q in ctx.captured_queries if 'FROM "auth_group"' in q["sql"]]
        self.assertEqual(len(grup), 1, grup)

    def test_lencana_aktivasi_tidak_memuat_semua_user(self):
        from accounts import aktivasi, dashboard

        admin = _user("adm", "Admin", "darat")
        daftar = _user("daftar", "Ketua Tim", "darat")
        User.objects.filter(pk=daftar.pk).update(is_active=False)
        with mock.patch.object(dashboard, "_matra_pengguna", side_effect=AssertionError("memuat semua user")):
            self.assertEqual(aktivasi.jumlah_menunggu(admin), 1)


class KomponenRusakTests(TestCase):
    def test_hanya_pemeriksaan_terakhir_yang_dihitung(self):
        from accounts import dashboard

        satuan = Satuan.objects.create(nama="S")
        pemeriksa = _biodata(_user("p"), satuan)
        vehicle = Vehicle.objects.create(nopol="B 3 R", merek="Hino", group_kendaraan="B")
        for kondisi in ("RB", "B"):  # the older inspection found it broken, the newer one fine
            hasil = PemeriksaanGolonganB.objects.create(
                pemeriksa=pemeriksa, vehicle=vehicle, pembagian_kelas="1", eselon_reparasi="1",
                macam_pemeriksaan="tehnis",
            )
            PemeriksaanGolonganBItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Motor", kondisi=kondisi)
        self.assertEqual(dashboard.komponen_rusak(None), ([], 0))
        # Newest broken: counted.
        hasil = PemeriksaanGolonganB.objects.create(
            pemeriksa=pemeriksa, vehicle=vehicle, pembagian_kelas="1", eselon_reparasi="1", macam_pemeriksaan="tehnis",
        )
        PemeriksaanGolonganBItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Motor", kondisi="RR")
        baris, total = dashboard.komponen_rusak(None)
        self.assertEqual((total, baris[0]["periksa"].pk), (1, hasil.pk))


class HapusKetuaBersamaanTests(TestCase):
    def test_anggota_yang_baru_masuk_tidak_ikut_terhapus(self):
        from accounts.views import _hapus_akun

        ketua = _user("ketua", "Ketua Tim")
        node = Anggota.add_root(user=ketua)
        # The node as the delete view loaded it, before a member was added.
        basi = Anggota.objects.get(pk=node.pk)
        anggota = _user("anggota", "Tim Pemeriksaan")
        Anggota.objects.get(pk=node.pk).add_child(user=anggota)
        self.assertFalse(_hapus_akun(ketua, basi))
        self.assertTrue(User.objects.filter(pk=ketua.pk).exists())
        self.assertTrue(Anggota.objects.filter(user=anggota).exists())
