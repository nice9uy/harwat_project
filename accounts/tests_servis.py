"""Catat Servis: a service recorded from the dashboard's vehicle list, which
starts the vehicle's Perlu Servis count again."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import km_jadwal
from accounts.models import Anggota, KmJadwal, PemeriksaanGolonganB, PemeriksaanGolonganBItem
from accounts.tests_bantu import akun, profil
from fleet.models import Servis, Vehicle


class CatatServisTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser(username="root", password="rahasia-123")
        self.orang = profil(self.root)
        self.client.login(username="root", password="rahasia-123")
        self.vehicle = Vehicle.objects.create(
            nopol="B 1 CS", merek="Hino", group_kendaraan="B", ditambahkan_oleh=self.root, penambah=self.orang,
        )
        KmJadwal.objects.filter(komponen="KM Kendaraan").update(interval_km=5000)
        self.hari_ini = timezone.localdate()

    def _url(self, vehicle=None):
        return reverse("accounts:servis_catat", args=[(vehicle or self.vehicle).uuid]) + "?kartu=perlu_servis&q=hino&page=2"

    def _periksa(self, km, hari_lalu=0, kondisi="B"):
        hasil = PemeriksaanGolonganB.objects.create(
            pemeriksa=self.orang, vehicle=self.vehicle, pembagian_kelas="1", eselon_reparasi="1",
            macam_pemeriksaan="tehnis", buku_jalan="ada", km_kendaraan=km,
        )
        PemeriksaanGolonganBItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Rem", kondisi=kondisi)
        PemeriksaanGolonganB.objects.filter(pk=hasil.pk).update(dibuat_pada=timezone.now() - timedelta(days=hari_lalu))

    def _data(self, **ubah):
        return {"tanggal": self.hari_ini.isoformat(), "jenis_servis": "Ganti oli", **ubah}

    def _tempo(self):
        return km_jadwal.perlu_servis(Vehicle.objects.filter(pk=self.vehicle.pk)).get(self.vehicle.pk)

    def test_recording_a_service_takes_the_vehicle_off_the_list(self):
        self._periksa(9000, hari_lalu=30)
        self.assertEqual(self._tempo(), "9000 km sejak awal")
        form = self.client.get(self._url())
        self.assertContains(form, "B 1 CS")
        self.assertContains(form, "9000 km sejak awal")
        self.assertContains(form, f'value="{self.hari_ini.isoformat()}"')  # today, unless changed
        response = self.client.post(self._url(), self._data(km="9.400", bengkel="Bengkel 202", biaya="750.000", keterangan="oli 5 liter"))
        self.assertContains(response, "sudah dicatat")
        self.assertIn("servis-tercatat", response["HX-Trigger"])  # the dashboard's numbers are out of date
        # Back to the list as it was: card, search and page.
        self.assertContains(response, "kartu=perlu_servis&amp;q=hino&amp;page=2")
        servis = Servis.objects.get()
        self.assertEqual(
            (servis.vehicle, servis.tanggal, servis.jenis_servis, servis.km, servis.bengkel, servis.biaya, servis.keterangan, servis.dicatat_oleh),
            (self.vehicle, self.hari_ini, "Ganti oli", 9400, "Bengkel 202", 750000, "oli 5 liter", self.root),
        )
        self.assertIsNone(self._tempo())

    def test_km_at_the_service_is_where_the_count_starts(self):
        self._periksa(4000, hari_lalu=90)
        self.client.post(self._url(), self._data(km=8000, tanggal=(self.hari_ini - timedelta(days=30)).isoformat()))
        self._periksa(12900, hari_lalu=5)
        self.assertIsNone(self._tempo())  # 4900 km, not 8900 since the last inspection
        self._periksa(13100)
        self.assertEqual(self._tempo(), "5100 km sejak servis terakhir")

    def test_parts_still_damaged_keep_it_on_the_list_and_the_page_says_so(self):
        self._periksa(9000, hari_lalu=3, kondisi="RB")
        response = self.client.post(self._url(), self._data())
        self.assertContains(response, "1 komponen belum diperbaiki")
        self.assertContains(response, "Form Perbaikan")

    def test_wrong_input_is_refused_and_kept_in_the_form(self):
        besok = (self.hari_ini + timedelta(days=1)).isoformat()
        for ubah, pesan in (
            ({"tanggal": besok}, "belum lewat"), ({"tanggal": ""}, "wajib"), ({"jenis_servis": "  "}, "wajib"),
            ({"km": "-5"}, "KM"), ({"biaya": "abc"}, "Biaya"),
        ):
            with self.subTest(ubah=ubah):
                response = self.client.post(self._url(), self._data(bengkel="Bengkel 202", **ubah))
                self.assertContains(response, 'class="text-xs text-red-600')
                self.assertContains(response, 'value="Bengkel 202"')
                self.assertContains(response, pesan)
        self.assertFalse(Servis.objects.exists())

    def test_the_same_form_sent_twice_is_one_service(self):
        for _ in range(2):
            self.assertContains(self.client.post(self._url(), self._data(km=100)), "sudah dicatat")
        self.assertEqual(Servis.objects.count(), 1)
        self.client.post(self._url(), self._data(jenis_servis="Tune up", km=100))  # another one the same day
        self.assertEqual(Servis.objects.count(), 2)

    def test_form_lists_earlier_services(self):
        Servis.objects.create(vehicle=self.vehicle, tanggal=self.hari_ini, jenis_servis="Tune up", km=7000, dicatat_oleh=self.root)
        response = self.client.get(self._url())
        self.assertContains(response, "Tune up")
        self.assertContains(response, "7000 km")

    def test_who_may_record(self):
        ketua = akun("ketua", "ketua_tim")
        Anggota.add_root(user=ketua)
        milik_ketua = Vehicle.objects.create(nopol="B 2 CS", merek="Hino", group_kendaraan="B", ditambahkan_oleh=ketua)
        akun("bos", "pimpinan")
        akun("perbaiki", "tim_perbaikan")
        daftar = reverse("accounts:dashboard_kendaraan")
        # A Ketua Tim: their own team's vehicles only.
        self.client.login(username="ketua", password="rahasia-123")
        self.assertContains(self.client.get(daftar, {"kartu": "total"}), "Catat Servis")
        self.assertEqual(self.client.post(self._url(), self._data()).status_code, 404)
        self.assertEqual(self.client.post(self._url(milik_ketua), self._data()).status_code, 200)
        self.assertEqual(Servis.objects.get().vehicle, milik_ketua)
        # A Pimpinan only looks.
        self.client.login(username="bos", password="rahasia-123")
        lihat = self.client.get(daftar, {"kartu": "total"})
        self.assertContains(lihat, "B 2 CS")
        self.assertNotContains(lihat, "Catat Servis")
        self.assertEqual(self.client.post(self._url(milik_ketua), self._data()).status_code, 403)
        # A Tim member has no dashboard; nobody without an account gets in.
        self.client.login(username="perbaiki", password="rahasia-123")
        self.assertEqual(self.client.post(self._url(milik_ketua), self._data()).status_code, 302)
        self.client.logout()
        self.assertEqual(self.client.post(self._url(milik_ketua), self._data()).status_code, 302)
        self.assertEqual(Servis.objects.count(), 1)

    def test_dashboard_opens_the_list_and_the_list_keeps_the_matra(self):
        halaman = self.client.get(reverse("accounts:dashboard"), {"matra": "darat"})
        self.assertContains(halaman, "Daftar kendaraan")
        self.assertContains(halaman, "servis: 'perlu_servis'")
        daftar = self.client.get(reverse("accounts:dashboard_kendaraan"), {"kartu": "total", "matra": "darat"})
        self.assertContains(daftar, 'name="matra" value="darat"')
        self.assertContains(daftar, f"{reverse('accounts:servis_catat', args=[self.vehicle.uuid])}?kartu=total&amp;matra=darat")
        for bagian in daftar.content.decode().split("hx-get=")[1:]:  # the pie's slices and paging too
            alamat = bagian.split('"')[1]
            if "?" in alamat:  # the search form carries it in a field (above)
                self.assertIn("matra=darat", alamat)

    def test_activity_feed_names_who_recorded_it(self):
        Servis.objects.create(vehicle=self.vehicle, tanggal=self.hari_ini, jenis_servis="Tune up", dicatat_oleh=self.root)
        kegiatan = self.client.get(reverse("accounts:dashboard")).context["kegiatan_terbaru"]
        self.assertEqual([k["oleh"] for k in kegiatan if k["jenis"] == "servis"], ["root"])

    def test_list_does_not_query_per_vehicle(self):
        def hitung():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(reverse("accounts:dashboard_kendaraan"), {"kartu": "total"})
            return len(ctx)
        sedikit = hitung()
        for i in range(5):
            Vehicle.objects.create(nopol=f"Z {i}", merek="Hino", group_kendaraan="B", ditambahkan_oleh=self.root, penambah=self.orang)
        self.assertEqual(hitung(), sedikit)
