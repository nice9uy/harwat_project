"""Analisis Armada: readiness trend per month, and the parts most often found damaged."""
import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts import analisis, golongan
from accounts.models import (
    KendaraanRusak, Laporan, PemeriksaanGolonganB, PemeriksaanGolonganBItem, PerbaikanGolonganB, Satuan,
    StatusBulanan,
)
from fleet.models import Vehicle

WIB = ZoneInfo("Asia/Jakarta")
SIAP, RINGAN, BERAT = Vehicle.Status.SIAP_PAKAI, Vehicle.Status.PERLU_SERVIS, Vehicle.Status.DALAM_PERBAIKAN


def _waktu(tahun, bulan, hari):
    return datetime.datetime(tahun, bulan, hari, 10, 0, tzinfo=WIB)


class _Data(TestCase):
    def setUp(self):
        self.satuan_a = Satuan.objects.create(nama="Satuan A")
        self.satuan_b = Satuan.objects.create(nama="Satuan B")
        self.orang_a = Laporan.objects.create(nip="1", nama="Ani", pangkat="P", jabatan="J", satuan=self.satuan_a, foto="x.jpg")
        self.orang_b = Laporan.objects.create(nip="2", nama="Budi", pangkat="P", jabatan="J", satuan=self.satuan_b, foto="x.jpg")

    def _kendaraan(self, nopol, merek="Toyota", penambah=None, dibuat=None):
        v = Vehicle.objects.create(nopol=nopol, merek=merek, group_kendaraan="B", penambah=penambah or self.orang_a)
        if dibuat:
            Vehicle.objects.filter(pk=v.pk).update(dibuat_pada=dibuat)
        return v

    def _periksa(self, vehicle, waktu, kesimpulan, **kondisi):
        """An inspection at ``waktu``; kondisi: nama_alat=kode."""
        hasil = PemeriksaanGolonganB.objects.create(
            pemeriksa=self.orang_a, vehicle=vehicle, pembagian_kelas="1", eselon_reparasi="1",
            macam_pemeriksaan="tehnis", buku_jalan="ada", kesimpulan=kesimpulan,
        )
        PemeriksaanGolonganB.objects.filter(pk=hasil.pk).update(dibuat_pada=waktu)
        items = {
            nama: PemeriksaanGolonganBItem.objects.create(pemeriksaan=hasil, nomor=i, nama_alat=nama, kondisi=kode)
            for i, (nama, kode) in enumerate(kondisi.items(), start=1)
        }
        golongan.perbarui_status(vehicle)
        return items


class StatusSebelumTests(_Data):
    """golongan.status_kendaraan(vehicle, sebelum=...): the status as it was then."""

    def test_status_at_a_past_moment(self):
        v = self._kendaraan("B 1 AA")
        items = self._periksa(v, _waktu(2026, 3, 10), "tidak_layak_pakai", Ban="RB")
        perbaikan = PerbaikanGolonganB.objects.create(teknisi=self.orang_a, item=items["Ban"], kondisi="B")
        PerbaikanGolonganB.objects.filter(pk=perbaikan.pk).update(dibuat_pada=_waktu(2026, 5, 2))
        rusak = KendaraanRusak.objects.create(vehicle=v, pelapor=self.orang_a)
        KendaraanRusak.objects.filter(pk=rusak.pk).update(dibuat_pada=_waktu(2026, 7, 1))
        self.assertEqual(golongan.status_kendaraan(v, sebelum=_waktu(2026, 2, 28)), SIAP)  # not yet inspected
        self.assertEqual(golongan.status_kendaraan(v, sebelum=_waktu(2026, 4, 30)), BERAT)
        self.assertEqual(golongan.status_kendaraan(v, sebelum=_waktu(2026, 6, 30)), SIAP)  # repaired in May
        self.assertEqual(golongan.status_kendaraan(v, sebelum=_waktu(2026, 7, 31)), BERAT)  # declared Rusak
        self.assertEqual(golongan.status_kendaraan(v), BERAT)


class CatatStatusTests(_Data):
    def test_this_month_is_recorded_and_updated(self):
        v = self._kendaraan("B 1 AA")
        analisis.catat_bulan_ini()
        bulan = timezone.localdate().replace(day=1)
        self.assertEqual(StatusBulanan.objects.get(vehicle=v, bulan=bulan).status, SIAP)
        Vehicle.objects.filter(pk=v.pk).update(status=BERAT)
        analisis.catat_bulan_ini()
        self.assertEqual(StatusBulanan.objects.get(vehicle=v, bulan=bulan).status, BERAT)
        self.assertEqual(StatusBulanan.objects.count(), 1)

    def test_past_months_are_rebuilt_once_from_the_history(self):
        hari_ini = timezone.localdate()
        dua_bulan_lalu = analisis.geser_bulan(hari_ini.replace(day=1), -2)
        v = self._kendaraan("B 1 AA", dibuat=_waktu(dua_bulan_lalu.year, dua_bulan_lalu.month, 1))
        self._periksa(v, _waktu(dua_bulan_lalu.year, dua_bulan_lalu.month, 5), "tidak_layak_pakai", Ban="RB")
        baru = self._kendaraan("B 2 AA")  # added this month: not in the past months
        analisis.lengkapi(bulan=3)
        rekam = dict(StatusBulanan.objects.filter(vehicle=v).values_list("bulan", "status"))
        self.assertEqual(rekam[dua_bulan_lalu], BERAT)
        self.assertEqual(rekam[analisis.geser_bulan(dua_bulan_lalu, 1)], BERAT)
        self.assertNotIn(hari_ini.replace(day=1), rekam)  # this month: catat_bulan_ini's
        self.assertFalse(StatusBulanan.objects.filter(vehicle=baru).exists())
        # A month that has rows is left as it is.
        StatusBulanan.objects.filter(vehicle=v, bulan=dua_bulan_lalu).update(status=SIAP)
        analisis.lengkapi(bulan=3)
        self.assertEqual(StatusBulanan.objects.get(vehicle=v, bulan=dua_bulan_lalu).status, SIAP)


class TutupBulanTests(_Data):
    """Once a month is over its rows are worked out again from the history,
    one time: the last hourly record may be older than the month's end."""

    def setUp(self):
        super().setUp()
        self.ini = timezone.localdate().replace(day=1)
        self.lalu = analisis.geser_bulan(self.ini, -1)
        for nama in ("_jam_dicatat", "_lengkap_hari", "_coba_lagi"):
            setattr(analisis, nama, None)
            self.addCleanup(setattr, analisis, nama, None)

    def _hari(self, hari):
        return _waktu(self.lalu.year, self.lalu.month, hari)

    def _catat(self, waktu):
        with mock.patch("django.utils.timezone.now", return_value=waktu):
            analisis.catat_bulan_ini()

    def _status(self, vehicle):
        return StatusBulanan.objects.get(vehicle=vehicle, bulan=self.lalu).status

    def test_changes_after_the_last_record_are_taken_in(self):
        v = self._kendaraan("B 1 AA", dibuat=self._hari(1))
        self._catat(self._hari(20))  # the penjadwal stopped after this
        self._periksa(v, self._hari(25), "tidak_layak_pakai", Ban="RB")
        baru = self._kendaraan("B 2 AA", dibuat=self._hari(26))
        analisis.lengkapi(bulan=2)
        self.assertEqual(self._status(v), BERAT)
        self.assertEqual(self._status(baru), SIAP)
        self.assertEqual(StatusBulanan.objects.count(), 2)

    def test_a_wrong_status_recorded_during_the_month_is_corrected(self):
        v = self._kendaraan("B 1 AA", dibuat=self._hari(1))
        self._periksa(v, self._hari(5), "tidak_layak_pakai", Ban="RB")
        Vehicle.objects.filter(pk=v.pk).update(status=SIAP)
        self._catat(self._hari(28))
        self.assertEqual(self._status(v), SIAP)
        analisis.lengkapi(bulan=2)
        self.assertEqual(self._status(v), BERAT)

    def test_an_inspection_in_the_last_hour_counts(self):
        v = self._kendaraan("B 1 AA", dibuat=self._hari(1))
        tengah_malam = timezone.make_aware(datetime.datetime.combine(self.ini, datetime.time.min))

        def jalan(menit):
            waktu = tengah_malam + datetime.timedelta(minutes=menit)
            with mock.patch("django.utils.timezone.now", return_value=waktu):
                analisis.catat_berkala()

        jalan(-60)
        self._periksa(v, tengah_malam - datetime.timedelta(minutes=30), "tidak_layak_pakai", Ban="RB")
        jalan(-1)
        self.assertEqual(self._status(v), SIAP)  # the hour was recorded already
        jalan(1)
        self.assertEqual(self._status(v), BERAT)

    def test_a_closed_month_is_left_alone(self):
        v = self._kendaraan("B 1 AA", dibuat=self._hari(1))
        self._catat(self._hari(20))
        analisis.lengkapi(bulan=2)
        # An inspection dated back into the month no longer changes it.
        self._periksa(v, self._hari(25), "tidak_layak_pakai", Ban="RB")
        with self.assertNumQueries(1):
            analisis.lengkapi(bulan=2)
        self.assertEqual(self._status(v), SIAP)

    def test_a_record_running_over_midnight_does_not_close_the_month(self):
        """The month and the time of a record come from one reading of the clock."""
        self._kendaraan("B 1 AA", dibuat=self._hari(1))
        tengah_malam = timezone.make_aware(datetime.datetime.combine(self.ini, datetime.time.min))
        sedetik = datetime.timedelta(seconds=1)
        with mock.patch("django.utils.timezone.now", side_effect=[tengah_malam - sedetik] + [tengah_malam + sedetik] * 5):
            analisis.catat_bulan_ini()
        baris = StatusBulanan.objects.get()
        self.assertEqual(baris.bulan, timezone.localtime(baris.dicatat_pada).date().replace(day=1))


class BulanTanpaDataTests(_Data):
    def test_a_month_without_data_is_not_drawn_as_zero_percent(self):
        lalu = analisis.geser_bulan(timezone.localdate().replace(day=1), -1)
        v = self._kendaraan("B 1 AA")
        StatusBulanan.objects.create(vehicle=v, bulan=lalu, status=BERAT)  # really 0% ready
        g = analisis._grafik(analisis.tren(None, bulan=3))["persen"]
        self.assertEqual([baris["nilai"] for baris in g["tabel"]], [["—"], ["0%"], ["100%"]])
        self.assertTrue(g["batang"][0]["judul"].endswith(": —"))
        self.assertEqual([b["kosong"] for b in g["batang"]], [True, False, False])

    def test_the_page_shows_it_and_explains_the_past_months(self):
        User.objects.create_superuser(username="root", password="rahasia-123")
        self._kendaraan("B 1 AA")
        self.client.login(username="root", password="rahasia-123")
        halaman = self.client.get(reverse("accounts:analisis"))
        self.assertContains(halaman, 'class="viz-sumbu viz-kosong"', count=11)
        self.assertContains(halaman, "Satuan dan group kendaraan yang sekarang")
        self.assertContains(halaman, "kendaraan yang sudah dihapus tidak ikut dihitung")

    def test_a_filter_without_vehicles_still_draws(self):
        g = analisis._grafik(analisis.tren(None, bulan=2))["persen"]
        self.assertEqual([baris["nilai"] for baris in g["tabel"]], [["—"], ["—"]])


class TrenTests(_Data):
    def test_counts_per_month_this_month_live(self):
        bulan_ini = timezone.localdate().replace(day=1)
        lalu = analisis.geser_bulan(bulan_ini, -1)
        a = self._kendaraan("B 1 AA")
        b = self._kendaraan("B 2 AA")
        c = self._kendaraan("B 3 BB", penambah=self.orang_b)
        StatusBulanan.objects.bulk_create([
            StatusBulanan(vehicle=a, bulan=lalu, status=SIAP),
            StatusBulanan(vehicle=b, bulan=lalu, status=BERAT),
            StatusBulanan(vehicle=c, bulan=lalu, status=RINGAN),
        ])
        Vehicle.objects.filter(pk=b.pk).update(status=SIAP)
        Vehicle.objects.filter(pk=c.pk).update(status=RINGAN)
        hasil = analisis.tren(None, bulan=2)
        self.assertEqual([m["bulan"] for m in hasil["bulan"]], [lalu, bulan_ini])
        self.assertEqual([(m["siap"], m["ringan"], m["berat"], m["total"]) for m in hasil["bulan"]], [(1, 1, 1, 3), (2, 1, 0, 3)])
        self.assertEqual(hasil["bulan"][1]["persen"], 66.7)
        # Per Satuan (of whoever added the vehicle): now and the month before.
        per = {s["nama"]: s for s in hasil["satuan"]}
        self.assertEqual((per["Satuan A"]["persen"], per["Satuan A"]["persen_lalu"]), (100.0, 50.0))
        self.assertEqual(per["Satuan A"]["selisih"], 50.0)
        # Filters.
        self.assertEqual(analisis.tren(None, bulan=2, satuan=self.satuan_b)["bulan"][1]["total"], 1)
        self.assertEqual(analisis.tren(None, bulan=2, golongan_kode="bermotor")["bulan"][1]["total"], 0)

    def test_scope_follows_the_dashboard(self):
        tim = User.objects.create_user(username="tim1")
        self._kendaraan("B 1 AA")
        mine = self._kendaraan("B 2 AA")
        Vehicle.objects.filter(pk=mine.pk).update(ditambahkan_oleh=tim)
        self.assertEqual(analisis.tren({tim.pk}, bulan=1)["bulan"][0]["total"], 1)


class KomponenTests(_Data):
    def test_parts_ranked_by_vehicles_hit(self):
        a, b = self._kendaraan("B 1 AA", merek="Toyota"), self._kendaraan("B 2 AA", merek="Isuzu")
        c = self._kendaraan("B 3 AA", merek="Toyota")
        self._periksa(a, _waktu(2026, 10, 1), "perlu_perbaikan", Ban="RR", Aki="RB", Lampu="B")
        self._periksa(a, _waktu(2026, 11, 1), "perlu_perbaikan", Ban="RR")  # found again: 2 findings, 1 vehicle
        self._periksa(b, _waktu(2026, 11, 2), "perlu_perbaikan", Ban="RB")
        self._periksa(c, _waktu(2026, 11, 3), "siap_pakai", Ban="B", Aki="B")
        self._periksa(c, _waktu(2024, 1, 1), "perlu_perbaikan", Rem="RB")  # out of the period
        hasil = analisis.komponen(None, dari=datetime.date(2026, 1, 1), sampai=datetime.date(2026, 12, 31))
        baris = [(k["nama"], k["kendaraan"], k["temuan"], k["rb"], k["rr"]) for k in hasil["komponen"]]
        self.assertEqual(baris, [("Ban", 2, 3, 1, 2), ("Aki", 1, 1, 1, 0)])
        self.assertEqual(hasil["komponen"][0]["persen_kumulatif"], 75.0)  # 3 of 4 findings
        merek = {m["merek"]: m for m in hasil["merek"]}
        self.assertEqual((merek["Toyota"]["kendaraan_rusak"], merek["Toyota"]["kendaraan"], merek["Toyota"]["temuan"]), (1, 2, 3))
        self.assertEqual(merek["Toyota"]["persen"], 50.0)
        self.assertEqual((merek["Isuzu"]["kendaraan_rusak"], merek["Isuzu"]["kendaraan"]), (1, 1))
        # Filtered by merk, unit, group.
        self.assertEqual([k["nama"] for k in analisis.komponen(None, merek="isuzu")["komponen"]], ["Ban"])
        self.assertEqual(analisis.komponen(None, satuan=self.satuan_b)["komponen"], [])
        self.assertEqual(analisis.komponen(None, golongan_kode="bermotor")["komponen"], [])


    def test_a_vehicle_counts_once_whatever_its_forms_or_the_spelling(self):
        """Inspected on two groups' forms, with the part written two ways: still one vehicle."""
        from accounts.models import PemeriksaanDiesel, PemeriksaanDieselItem

        a = self._kendaraan("B 1 AA", merek="Hino")
        self._periksa(a, _waktu(2026, 11, 1), "perlu_perbaikan", Radiator="RR")
        lama = PemeriksaanDiesel.objects.create(
            pemeriksa=self.orang_a, vehicle=a, km_berfungsi="ya", jam_mesin_berfungsi="ya",
            buku_pemeliharaan="ada", kondisi_ranmor="jalan", macam_pemeriksaan="tehnis",
        )
        PemeriksaanDieselItem.objects.create(
            pemeriksaan=lama, nomor=1, nama_alat="radiator ", satuan="bh", jumlah_riil=1, jumlah_nyata=1, kondisi="RB",
        )
        hasil = analisis.komponen(None)
        self.assertEqual([(k["kendaraan"], k["temuan"], k["rb"], k["rr"]) for k in hasil["komponen"]], [(1, 2, 1, 1)])
        self.assertEqual([(m["kendaraan_rusak"], m["temuan"], m["persen"]) for m in hasil["merek"]], [(1, 2, 100.0)])


class MenuAnalisisTests(_Data):
    def setUp(self):
        super().setUp()
        self.root = User.objects.create_superuser(username="root", password="rahasia-123")
        self.url = reverse("accounts:analisis")

    def test_menu_and_two_tabs(self):
        self.client.login(username="root", password="rahasia-123")
        dashboard = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(dashboard, f'href="{self.url}"')
        self.assertContains(dashboard, "Analisis Armada")
        kesiapan = self.client.get(self.url)
        self.assertContains(kesiapan, "Tren Kesiapan")
        self.assertContains(kesiapan, "% Siap")
        komponen = self.client.get(self.url, {"tab": "komponen"})
        self.assertContains(komponen, "Komponen Sering Rusak")
        self.assertContains(komponen, "Per Merk/Type")

    def test_admin_and_pimpinan_see_it_tim_does_not(self):
        for nama, grup, boleh in (("adm", "Admin", True), ("pim", "Pimpinan", True), ("tp", "Tim Pemeriksaan", False)):
            user = User.objects.create_user(username=nama, password="rahasia-123")
            g, _ = Group.objects.get_or_create(name=grup)
            user.groups.add(g)
            self.client.login(username=nama, password="rahasia-123")
            status = self.client.get(self.url).status_code
            self.assertEqual(status == 200, boleh, nama)

    def test_excel_of_the_parts(self):
        a = self._kendaraan("B 1 AA")
        self._periksa(a, timezone.now(), "perlu_perbaikan", Ban="RR")
        self.client.login(username="root", password="rahasia-123")
        respon = self.client.get(self.url, {"tab": "komponen", "unduh": "excel"})
        self.assertEqual(respon["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn("komponen-sering-rusak", respon["Content-Disposition"])

    def test_excel_says_which_merk_it_was_narrowed_to(self):
        from io import BytesIO

        from openpyxl import load_workbook

        self.client.login(username="root", password="rahasia-123")
        respon = self.client.get(self.url, {"tab": "komponen", "unduh": "excel", "merek": "Hino"})
        self.assertIn('Merk/Type "Hino"', load_workbook(BytesIO(respon.content)).active["A2"].value)

    def test_query_count_does_not_grow_with_vehicles(self):
        self.client.login(username="root", password="rahasia-123")
        for i in range(3):
            self._periksa(self._kendaraan(f"B {i} QQ"), timezone.now(), "perlu_perbaikan", Ban="RR")
        analisis.catat_bulan_ini()
        self.client.get(self.url)
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as sedikit:
            self.client.get(self.url)
            self.client.get(self.url, {"tab": "komponen"})
        for i in range(3, 9):
            self._periksa(self._kendaraan(f"B {i} QQ"), timezone.now(), "perlu_perbaikan", Ban="RR", Aki="RB")
        analisis.catat_bulan_ini()
        with CaptureQueriesContext(connection) as banyak:
            self.client.get(self.url)
            self.client.get(self.url, {"tab": "komponen"})
        self.assertEqual(len(sedikit), len(banyak))


class SatuanBawaanTests(_Data):
    """The Satuan field starts on the unit of the user's own account."""

    def setUp(self):
        super().setUp()
        self.root = User.objects.create_superuser(username="root", password="rahasia-123")
        self.url = reverse("accounts:analisis")
        self.client.login(username="root", password="rahasia-123")

    def _beri_satuan(self, satuan):
        self.root.publik.satuan = satuan
        self.root.publik.save(update_fields=["satuan"])

    def test_opens_on_the_users_own_unit(self):
        self._beri_satuan(self.satuan_b)
        self._kendaraan("B 1 AA")  # Satuan A
        self._kendaraan("B 2 BB", penambah=self.orang_b)  # Satuan B
        for tab in ("kesiapan", "komponen"):
            respon = self.client.get(self.url, {"tab": tab})
            self.assertEqual(respon.context["f"]["satuan"], self.satuan_b, tab)
            self.assertContains(respon, f'name="satuan" :value="nilai" value="{self.satuan_b.uuid}"')
        kesiapan = self.client.get(self.url)
        self.assertEqual([s["nama"] for s in kesiapan.context["data"]["satuan"]], ["Satuan B"])

    def test_emptied_and_applied_shows_every_unit(self):
        self._beri_satuan(self.satuan_b)
        respon = self.client.get(self.url, {"satuan": ""})
        self.assertIsNone(respon.context["f"]["satuan"])

    def test_another_unit_can_be_picked(self):
        self._beri_satuan(self.satuan_b)
        respon = self.client.get(self.url, {"satuan": str(self.satuan_a.uuid)})
        self.assertEqual(respon.context["f"]["satuan"], self.satuan_a)

    def test_no_unit_on_the_account_starts_on_every_unit(self):
        respon = self.client.get(self.url)
        self.assertIsNone(respon.context["f"]["satuan"])

    def test_own_unit_offered_even_before_anyone_of_it_reported(self):
        baru = Satuan.objects.create(nama="Satuan C")
        self._beri_satuan(baru)
        respon = self.client.get(self.url)
        self.assertIn({"v": str(baru.uuid), "l": "Satuan C"}, respon.context["satuan_opsi"])
        self.assertEqual(respon.context["f"]["satuan"], baru)
