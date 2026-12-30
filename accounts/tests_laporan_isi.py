"""What the PDF and Excel reports hold: long and odd text, big teams, and
numbers that agree with the page they are made from."""
from datetime import timedelta
from io import BytesIO
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from accounts import laporan_pdf
from accounts.models import (
    Anggota, Laporan, PemeriksaanDiesel, PemeriksaanDieselItem, PemeriksaanGolonganB, PemeriksaanGolonganBItem,
    PerbaikanDiesel, PerbaikanGolonganB, Satuan,
)
from fleet.models import Vehicle

PANJANG = "kampas aus dan harus diganti " * 250


class _Data(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        self.satuan = Satuan.objects.create(nama="Yonif 202")
        self.vehicle = Vehicle.objects.create(nopol="B 1 X", merek="Hino", group_kendaraan="B")

    def _biodata(self, user, nama="Budi", nip="1"):
        return Laporan.objects.create(
            nip=nip, nama=nama, pangkat="Kapten", jabatan="Teknisi", satuan=self.satuan, akun=user,
        )

    def _periksa(self, oleh, hari_lalu=0, keterangan="", catatan=""):
        hasil = PemeriksaanGolonganB.objects.create(
            pemeriksa=oleh, vehicle=self.vehicle, pembagian_kelas="1", eselon_reparasi="1",
            macam_pemeriksaan="tehnis", buku_jalan="ada", keterangan=catatan, foto_km="pemeriksaan/km-asli.jpg",
        )
        PemeriksaanGolonganB.objects.filter(pk=hasil.pk).update(dibuat_pada=timezone.now() - timedelta(days=hari_lalu))
        return PemeriksaanGolonganBItem.objects.create(
            pemeriksaan=hasil, nomor=1, nama_alat="Rem", kondisi="RB", keterangan=keterangan,
        )

    def _teks_pdf(self, url, query=None):
        """(response, the PDF's texts outside its tables)."""
        asli, teks = laporan_pdf._dokumen, []

        def catat(isi, *args, **kwargs):
            teks.extend(f.getPlainText() for f in isi if hasattr(f, "getPlainText"))
            return asli(isi, *args, **kwargs)

        with mock.patch.object(laporan_pdf, "_dokumen", catat):
            return self.client.get(url, query or {}), teks


class TeksPanjangTests(_Data):
    """A Keterangan has no length limit, so a table row can be taller than a page."""

    def test_every_pdf_holds_a_long_keterangan(self):
        orang = self._biodata(self.root)
        item = self._periksa(orang, keterangan=PANJANG, catatan=PANJANG)
        perbaikan = PerbaikanGolonganB.objects.create(teknisi=orang, item=item, kondisi="RB", keterangan=PANJANG)
        for url, query in (
            (reverse("accounts:rekap_kerusakan"), {"unduh": "pdf"}),
            (reverse("accounts:laporan_rusak"), {"tab": "sparepart", "unduh": "pdf"}),
            (reverse("accounts:laporan_pemeriksaan_pdf", args=["B", item.pemeriksaan.uuid]), {}),
            (reverse("accounts:laporan_perbaikan_pdf", args=["B", perbaikan.uuid]), {}),
        ):
            with self.subTest(url=url):
                response = self.client.get(url, query)
                self.assertTrue(response.content.startswith(b"%PDF"))


class KarakterKendaliTests(_Data):
    """Text pasted from Word carries control characters that Excel and Word files can't hold."""

    def test_excel_and_word_leave_them_out(self):
        self._periksa(self._biodata(self.root), keterangan="bocor\x0bganti\x01")
        response = self.client.get(reverse("accounts:rekap_kerusakan"), {"unduh": "excel"})
        baris = list(load_workbook(BytesIO(response.content)).active.values)
        self.assertEqual(baris[4][-1], "bocor ganti ")

        Satuan.objects.create(nama="Yon\x0bZ")
        response = self.client.get(reverse("accounts:satuan_ekspor"))
        self.assertIn("Yon Z", [b[0] for b in load_workbook(BytesIO(response.content)).active.values])

        Vehicle.objects.update(merek="Hi\x0bno")
        response = self.client.get(reverse("accounts:laporan_penambahan"), {"unduh": "qr", "dari": "", "sampai": ""})
        self.assertEqual(response.status_code, 200)


class LaporanTimPdfTests(_Data):
    def setUp(self):
        super().setUp()
        self.tim = Anggota.add_root(user=User.objects.create_user(username="ketua"))

    def _anggota(self, username):
        user = User.objects.create_user(username=username, first_name="Sersan Mayor", last_name="Budi Santoso")
        Anggota.objects.get(pk=self.tim.pk).add_child(user=user)
        return user

    def test_a_big_team_still_fits_the_qr_code(self):
        for i in range(60):
            self._anggota(f"anggota{i}")
        response = self.client.get(reverse("accounts:laporan_tim_pdf", args=[self.tim.uuid]))
        self.assertTrue(response.content.startswith(b"%PDF"))
        teks = laporan_pdf._teks_qr("Judul", [("Tim", [("Ketua Tim", "A")]), ("Personil", [("Tim", "é" * 50)] * 60)])
        self.assertLessEqual(len(teks.encode()), laporan_pdf.MAKS_QR)
        self.assertTrue(teks.startswith("Judul\n[Tim]\nKetua Tim: A\n"))
        self.assertIn("baris lagi", teks.splitlines()[-1])

    def test_a_members_pdf_lists_their_own_work_not_what_is_left_of_the_teams(self):
        sepi, sibuk = self._biodata(self._anggota("sepi"), "Sepi", "2"), self._biodata(self._anggota("sibuk"), "Sibuk", "3")
        self._periksa(sepi, hari_lalu=30)
        self._periksa(sepi, hari_lalu=31)
        with mock.patch("accounts.laporan_tim.MAKS_AKTIVITAS", 3):
            for _ in range(5):
                self._periksa(sibuk)
            url = reverse("accounts:laporan_anggota_pdf", args=[self.tim.uuid, "sepi"])
            _, teks = self._teks_pdf(url)
            self.assertIn("Pemeriksaan (2)", teks)
            self.assertFalse([t for t in teks if "terbaru" in t])
            # More than the PDF lists: the count is the real one, and it says so.
            _, teks = self._teks_pdf(reverse("accounts:laporan_anggota_pdf", args=[self.tim.uuid, "sibuk"]))
            self.assertIn("Pemeriksaan (5)", teks)
            self.assertTrue([t for t in teks if "3 kegiatan terbaru" in t])
            # The modal's own list is the team's newest: it says that too.
            self.assertContains(
                self.client.get(reverse("accounts:laporan_tim_detail", args=[self.tim.uuid])), "Kegiatan lama anggota ini ada di PDF",
            )

    def test_a_members_pdf_is_for_the_teams_own_people(self):
        User.objects.create_user(username="orang_luar")
        for nama, status in (("ketua", 200), ("orang_luar", 404), ("tidak_ada", 404)):
            url = reverse("accounts:laporan_anggota_pdf", args=[self.tim.uuid, nama])
            self.assertEqual(self.client.get(url).status_code, status, nama)


class IsiPemeriksaanTests(_Data):
    def test_pdf_leaves_out_the_internal_id_and_the_photos_path(self):
        item = self._periksa(self._biodata(self.root))
        data = dict(laporan_pdf._data_pemeriksaan(item.pemeriksaan))
        self.assertNotIn("Uuid", data)
        self.assertEqual(data["Foto KM Kendaraan"], "Ada")

    def test_recap_without_a_unit_counts_no_unit(self):
        with mock.patch.object(laporan_pdf, "_tabel_data", wraps=laporan_pdf._tabel_data) as tabel:
            laporan_pdf.buat_pdf_rekap_kerusakan("uji", [("-", 0, 1), ("Yonif", 1, 0)], ["A"], [10, 20], [])
        self.assertEqual(tabel.call_args_list[0].args[2], [[2, 1, 1, 0, 1]])

    def test_recap_excel_names_every_filter(self):
        self._periksa(self._biodata(self.root))
        response = self.client.get(reverse("accounts:rekap_kerusakan"), {"unduh": "excel", "kondisi": "RB", "q": "Rem"})
        keterangan = load_workbook(BytesIO(response.content)).active["A2"].value
        self.assertIn("Kondisi sekarang Rusak Berat", keterangan)
        self.assertIn('cari "Rem"', keterangan)


class GroupBerubahTests(_Data):
    """The report lists a vehicle by its records, so its modal shows them after a group change too."""

    def test_modals_show_the_records_of_the_former_group(self):
        orang = self._biodata(self.root)
        hasil = PemeriksaanDiesel.objects.create(
            pemeriksa=orang, vehicle=self.vehicle, km_berfungsi="ya", jam_mesin_berfungsi="ya",
            buku_pemeliharaan="ada", kondisi_ranmor="jalan", macam_pemeriksaan="tehnis",
        )
        item = PemeriksaanDieselItem.objects.create(
            pemeriksaan=hasil, nomor=1, nama_alat="Radiator", satuan="bh", jumlah_riil=1, jumlah_nyata=1, kondisi="RB",
        )
        perbaikan = PerbaikanDiesel.objects.create(teknisi=orang, item=item, kondisi="B")
        baru = self._periksa(orang)
        for nama, catatan, urutan in (
            ("pemeriksaan", hasil, [baru.pemeriksaan.uuid, hasil.uuid]), ("perbaikan", perbaikan, [perbaikan.uuid]),
        ):
            response = self.client.get(reverse(f"accounts:laporan_{nama}_detail", args=[self.vehicle.uuid]))
            self.assertEqual([r.uuid for r in response.context["riwayat"]], urutan)
            pdf = reverse(f"accounts:laporan_{nama}_pdf", args=["diesel", catatan.uuid])
            self.assertContains(response, f'href="{pdf}"')
            self.assertEqual(self.client.get(pdf).status_code, 200)
