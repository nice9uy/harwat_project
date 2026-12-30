"""Laporan Pemeriksaan rows open a modal with the vehicle's inspections and inspectors."""
import tempfile

from django.contrib.auth.models import Group, User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.tests_bantu import akun
from accounts.models import Laporan, PemeriksaanGolonganB, PemeriksaanGolonganBItem, Satuan
from fleet.models import Vehicle


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class LaporanPemeriksaanDetailTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        self.satuan = Satuan.objects.create(nama="Yonif 202")
        self.vehicle = Vehicle.objects.create(nopol="B 1 X", merek="Hino", no_chasis="C1", no_mesin="M1")

    def _biodata(self, nip, nama):
        return Laporan.objects.create(
            nip=nip, nama=nama, pangkat="Kapten", jabatan="Teknisi", satuan=self.satuan, foto="x.gif",
        )

    def _pemeriksaan(self, pemeriksa, rusak=1):
        hasil = PemeriksaanGolonganB.objects.create(
            pemeriksa=pemeriksa, vehicle=self.vehicle, pembagian_kelas="1", eselon_reparasi="1",
            macam_pemeriksaan="tehnis", buku_jalan="ada", kesatuan=self.satuan,
        )
        for nomor in range(1, 6):
            PemeriksaanGolonganBItem.objects.create(
                pemeriksaan=hasil, nomor=nomor, nama_alat=f"Alat {nomor}", kondisi="RB" if nomor <= rusak else "B",
            )
        return hasil

    def _url(self):
        return reverse("accounts:laporan_pemeriksaan_detail", args=[self.vehicle.uuid])

    def test_report_rows_open_the_detail_modal(self):
        hasil = self._pemeriksaan(self._biodata("1", "Budi"))
        response = self.client.get(reverse("accounts:laporan_pemeriksaan"))
        self.assertContains(response, f'hx-get="{self._url()}"')
        self.assertEqual(hasil.vehicle.nopol, response.context["halaman"][0][0][1])
        self.assertContains(response, 'id="laporan-modal-body"')

    def test_tabs_list_inspections_and_personnel_once_per_person(self):
        budi, budi_lagi, ani = self._biodata("1", "Budi"), self._biodata("1", "Budi"), self._biodata("2", "Ani")
        pertama = self._pemeriksaan(budi, rusak=2)
        self._pemeriksaan(budi_lagi)
        self._pemeriksaan(ani)
        response = self.client.get(self._url(), {"pemeriksaan": pertama.uuid})
        self.assertContains(response, "Riwayat Pemeriksaan")
        self.assertContains(response, "Personil yang Memeriksa")
        self.assertEqual(len(response.context["riwayat"]), 3)
        self.assertEqual(response.context["dipilih"], pertama.uuid)
        self.assertContains(response, "Dipilih", count=1)
        personil = {p["biodata"].nip: p["jumlah"] for p in response.context["personil"]}
        self.assertEqual(personil, {"1": 2, "2": 1})
        baris = next(h for h in response.context["riwayat"] if h.pk == pertama.pk)
        self.assertEqual((baris.jumlah_baik, baris.jumlah_perlu), (3, 2))

    def test_query_count_does_not_grow(self):
        self._pemeriksaan(self._biodata("1", "Budi"))

        def hitung():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(self._url())
            return len(ctx)
        sedikit = hitung()
        for i in range(4):
            self._pemeriksaan(self._biodata(str(10 + i), f"Orang {i}"))
        self.assertEqual(sedikit, hitung())

    def test_menu_access_follows_laporan_pemeriksaan(self):
        user = User.objects.create_user(username="tim", password="rahasia-123")
        user.groups.add(Group.objects.get(name="Tim Pemeriksaan"))
        self.client.login(username="tim", password="rahasia-123")
        response = self.client.get(self._url())
        self.assertNotEqual(response.status_code, 200)

    def test_pdf_export_of_one_inspection(self):
        from accounts.models import PerbaikanGolonganB

        pemeriksa = self._biodata("1", "Budi")
        hasil = self._pemeriksaan(pemeriksa, rusak=2)
        PerbaikanGolonganB.objects.create(teknisi=pemeriksa, item=hasil.items.get(nomor=1), kondisi="B")
        url = reverse("accounts:laporan_pemeriksaan_pdf", args=["B", hasil.uuid])
        modal = self.client.get(self._url())
        self.assertContains(modal, f'href="{url}"')
        response = self.client.get(url)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertIn("inline", response["Content-Disposition"])
        self.assertIn("attachment", self.client.get(url, {"unduh": 1})["Content-Disposition"])
        self.assertEqual(self.client.get(reverse("accounts:laporan_pemeriksaan_pdf", args=["x", hasil.uuid])).status_code, 404)
        self.assertEqual(self.client.get(reverse("accounts:laporan_pemeriksaan_pdf", args=["diesel", hasil.uuid])).status_code, 404)

    def test_pdf_for_every_group(self):
        from accounts.models import PemeriksaanBermotor, PemeriksaanBermotorItem, PemeriksaanDiesel, PemeriksaanDieselItem

        pemeriksa = self._biodata("1", "Budi")
        bermotor = PemeriksaanBermotor.objects.create(
            pemeriksa=pemeriksa, vehicle=self.vehicle, buku_harian="ada", macam_pemeriksaan="tehnis",
        )
        PemeriksaanBermotorItem.objects.create(pemeriksaan=bermotor, nomor=1, nama_alat="Mesin", kondisi="HP")
        diesel = PemeriksaanDiesel.objects.create(
            pemeriksa=pemeriksa, vehicle=self.vehicle, km_berfungsi="ya", jam_mesin_berfungsi="ya",
            buku_pemeliharaan="ada", kondisi_ranmor="jalan", macam_pemeriksaan="tehnis",
        )
        PemeriksaanDieselItem.objects.create(
            pemeriksaan=diesel, nomor=1, nama_alat="Radiator", satuan="bh", jumlah_riil=1, jumlah_nyata=1, kondisi="ADA",
        )
        for kode, hasil in (("bermotor", bermotor), ("diesel", diesel)):
            response = self.client.get(reverse("accounts:laporan_pemeriksaan_pdf", args=[kode, hasil.uuid]))
            self.assertEqual(response.status_code, 200, kode)
            self.assertTrue(response.content.startswith(b"%PDF"), kode)


TINY_GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00"
    b",\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class LaporanPerbaikanDanPenambahanTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        self.satuan = Satuan.objects.create(nama="Yonif 202")
        self.vehicle = Vehicle.objects.create(nopol="B 1 X", merek="Hino", no_chasis="C1", no_mesin="M1")

    def _biodata(self, nip, nama):
        return Laporan.objects.create(
            nip=nip, nama=nama, pangkat="Kapten", jabatan="Teknisi", satuan=self.satuan, foto="x.gif",
        )

    def _perbaikan(self, teknisi, n=1):
        from accounts.models import PerbaikanGolonganB

        hasil = PemeriksaanGolonganB.objects.create(
            pemeriksa=self._biodata("9", "Pemeriksa"), vehicle=self.vehicle, pembagian_kelas="1",
            eselon_reparasi="1", macam_pemeriksaan="tehnis", buku_jalan="ada",
        )
        item = PemeriksaanGolonganBItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Motor", kondisi="RB")
        return [PerbaikanGolonganB.objects.create(teknisi=teknisi, item=item, kondisi="RR") for _ in range(n)]

    def test_perbaikan_rows_open_modal_with_repairs_and_technicians(self):
        budi = self._biodata("1", "Budi")
        pertama, kedua = self._perbaikan(budi, n=2)
        self._perbaikan(self._biodata("2", "Ani"))
        detail = reverse("accounts:laporan_perbaikan_detail", args=[self.vehicle.uuid])
        laporan = self.client.get(reverse("accounts:laporan_perbaikan"))
        self.assertContains(laporan, f'hx-get="{detail}"')
        self.assertEqual(len(laporan.context["halaman"].object_list), 1)  # one row per vehicle
        modal = self.client.get(detail, {"perbaikan": pertama.uuid})
        self.assertContains(modal, "Riwayat Perbaikan")
        self.assertContains(modal, "Personil yang Memperbaiki")
        self.assertEqual(len(modal.context["riwayat"]), 3)
        self.assertContains(modal, "Dipilih", count=1)
        self.assertEqual({p["biodata"].nip: p["jumlah"] for p in modal.context["personil"]}, {"1": 2, "2": 1})
        pdf = reverse("accounts:laporan_perbaikan_pdf", args=["B", pertama.uuid])
        self.assertContains(modal, f'href="{pdf}"')
        response = self.client.get(pdf)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_perbaikan_modal_query_count_does_not_grow(self):
        self._perbaikan(self._biodata("1", "Budi"))
        url = reverse("accounts:laporan_perbaikan_detail", args=[self.vehicle.uuid])

        def hitung():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(url)
            return len(ctx)
        sedikit = hitung()
        for i in range(3):
            self._perbaikan(self._biodata(str(10 + i), f"Orang {i}"), n=2)
        self.assertEqual(sedikit, hitung())

    def test_form_tambah_saves_biodata_as_penambah(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        fotos = [SimpleUploadedFile(f"m{i}.gif", TINY_GIF, content_type="image/gif") for i in range(4)]
        url = reverse("fleet:vehicle_create") + "?group=B&penambah=1&next=" + reverse("accounts:form_tambah")
        form = self.client.get(url, HTTP_HX_REQUEST="true")
        self.assertContains(form, 'hx-include="#form-tambah-biodata"')
        self.assertContains(form, "penambah=1")
        data = {
            "kepemilikan": "organik", "nopol": "B 7 X", "merek": "Isuzu", "foto": fotos,
            "penambah-nip": "123", "penambah-nama": "Sari", "penambah-pangkat": "Letda",
            "penambah-jabatan": "Staf", "penambah-satuan": self.satuan.pk,
            "penambah-foto": SimpleUploadedFile("p.gif", TINY_GIF, content_type="image/gif"),
        }
        response = self.client.post(url, data, HTTP_HX_REQUEST="true")
        self.assertEqual(response["HX-Redirect"], reverse("accounts:form_tambah"))
        vehicle = Vehicle.objects.get(nopol="B 7 X")
        self.assertEqual(vehicle.penambah.nama, "Sari")
        self.assertEqual(vehicle.penambah.akun, self.root)
        self.assertEqual(vehicle.ditambahkan_oleh, self.root)
        # Only one of the two "foto" fields is the biodata photo.
        self.assertEqual(vehicle.fotos.count(), 4)

    def test_form_tambah_without_complete_biodata_saves_nothing(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        fotos = [SimpleUploadedFile(f"m{i}.gif", TINY_GIF, content_type="image/gif") for i in range(4)]
        url = reverse("fleet:vehicle_create") + "?group=B&penambah=1"
        response = self.client.post(url, {"kepemilikan": "organik", "nopol": "B 8 X", "merek": "Isuzu", "foto": fotos}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Biodata pemeriksa belum lengkap")
        self.assertFalse(Vehicle.objects.filter(nopol="B 8 X").exists())

    def test_penambahan_rows_open_modal_and_pdf(self):
        self.vehicle.penambah = self._biodata("5", "Sari")
        self.vehicle.ditambahkan_oleh = self.root
        self.vehicle.save()
        lama = Vehicle.objects.create(nopol="B 2 X", merek="Hino")
        detail = reverse("accounts:laporan_penambahan_detail", args=[self.vehicle.uuid])
        laporan = self.client.get(reverse("accounts:laporan_penambahan"))
        self.assertContains(laporan, f'hx-get="{detail}"')
        modal = self.client.get(detail)
        self.assertContains(modal, "Detail Kendaraan/Barang")
        self.assertContains(modal, "Personil yang Menambahkan")
        self.assertContains(modal, "Sari")
        self.assertContains(modal, reverse("accounts:laporan_penambahan_pdf", args=[self.vehicle.uuid]))
        self.assertContains(
            self.client.get(reverse("accounts:laporan_penambahan_detail", args=[lama.uuid])), "belum tercatat",
        )
        for v in (self.vehicle, lama):
            response = self.client.get(reverse("accounts:laporan_penambahan_pdf", args=[v.uuid]))
            self.assertTrue(response.content.startswith(b"%PDF"))

    def test_laporan_penambahan_role_can_see_the_qr_code(self):
        from accounts import roles

        self.assertIn("fleet:vehicle_qr", roles.MENU_VIEWS["laporan_penambahan"])


class QrLaporanTests(TestCase):
    def test_qr_text_has_vehicle_and_personnel(self):
        from accounts.laporan_pdf import _data_kendaraan_qr, _personil_qr, _teks_qr

        satuan = Satuan.objects.create(nama="Yonif 202")
        vehicle = Vehicle.objects.create(nopol="B 1 X", merek="Hino", no_chasis="C1")
        teknisi = Laporan.objects.create(
            nip="123", nama="Budi", pangkat="Kapten", jabatan="Teknisi", satuan=satuan, foto="x.gif",
        )
        teks = _teks_qr("Laporan Perbaikan Kendaraan", [
            _data_kendaraan_qr(vehicle, "Golongan B"), _personil_qr("Personil yang Memperbaiki", teknisi),
        ])
        for baris in ("Laporan Perbaikan Kendaraan", "No. Registrasi: B 1 X", "No. Mesin: -",
                      "[Personil yang Memperbaiki]", "NRP: 123", "Nama: Budi", "Satuan: Yonif 202"):
            self.assertIn(baris, teks.split("\n"))


class LaporanFilterSatuanTests(TestCase):
    """The vehicle reports and Laporan Rusak: a Satuan filter, for a superuser only."""

    def setUp(self):
        from accounts.models import PemeriksaanGolonganB, PemeriksaanGolonganBItem, PerbaikanGolonganB, Satuan
        User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        self.satuan = {}
        for nama in ("Alfa", "Bravo"):
            satuan = Satuan.objects.create(nama=nama)
            self.satuan[nama] = satuan
            orang = Laporan.objects.create(
                nip=nama, nama=f"Orang {nama}", pangkat="P", jabatan="J", satuan=satuan, foto="x.jpg",
            )
            vehicle = Vehicle.objects.create(nopol=f"B 1 {nama.upper()}", merek="Uji", group_kendaraan="B", penambah=orang)
            periksa = PemeriksaanGolonganB.objects.create(
                pemeriksa=orang, vehicle=vehicle, pembagian_kelas="1", eselon_reparasi="1",
                macam_pemeriksaan="tehnis", buku_jalan="ada",
            )
            item = PemeriksaanGolonganBItem.objects.create(pemeriksaan=periksa, nomor=1, nama_alat="Motor", kondisi="RR")
            PerbaikanGolonganB.objects.create(teknisi=orang, item=item, kondisi="B")

    LAPORAN = (
        ("accounts:laporan_pemeriksaan", {}), ("accounts:laporan_perbaikan", {}), ("accounts:laporan_penambahan", {}),
        ("accounts:laporan_rusak", {}), ("accounts:laporan_rusak", {"tab": "sparepart"}),
    )

    def test_a_superuser_gets_the_filter_between_the_dates_and_terapkan(self):
        for nama, tab in self.LAPORAN:
            html = self.client.get(reverse(nama), tab).content.decode()
            self.assertLess(html.index('name="sampai"'), html.index('name="satuan"'), nama)
            self.assertLess(html.index('name="satuan"'), html.index(">Terapkan<"), nama)

    def test_it_narrows_the_report(self):
        for nama in ("accounts:laporan_pemeriksaan", "accounts:laporan_perbaikan", "accounts:laporan_penambahan"):
            alfa = self.client.get(reverse(nama), {"satuan": self.satuan["Alfa"].uuid})
            self.assertContains(alfa, "B 1 ALFA", msg_prefix=nama)
            self.assertNotContains(alfa, "B 1 BRAVO", msg_prefix=nama)

    def test_nobody_else_gets_it(self):
        admin = User.objects.create_user(username="admin1", password="rahasia-123")
        admin.groups.add(Group.objects.get(name="Admin"))
        self.client.login(username="admin1", password="rahasia-123")
        for nama, tab in self.LAPORAN:
            self.assertNotContains(self.client.get(reverse(nama), tab), 'name="satuan"', msg_prefix=nama)

    def test_reports_filter_by_date_between_golongan_and_terapkan(self):
        import datetime

        from django.utils import timezone

        from accounts.models import KendaraanRusak
        KendaraanRusak.objects.create(
            vehicle=Vehicle.objects.get(nopol="B 1 ALFA"), pelapor=Laporan.objects.get(nip="Alfa"), alasan="Patah",
        )
        hari_ini = timezone.localdate()
        besok = (hari_ini + datetime.timedelta(days=1)).isoformat()
        kemarin = (hari_ini - datetime.timedelta(days=1)).isoformat()
        for nama in (
            "accounts:laporan_pemeriksaan", "accounts:laporan_perbaikan", "accounts:laporan_penambahan",
            "accounts:laporan_rusak",
        ):
            semua = self.client.get(reverse(nama))
            html = semua.content.decode()
            self.assertLess(html.index('name="golongan"'), html.index('name="dari"'), nama)
            self.assertLess(html.index('name="sampai"'), html.index(">Terapkan<"), nama)
            self.assertGreater(semua.context["total"], 0, nama)
            self.assertEqual(self.client.get(reverse(nama), {"dari": besok}).context["total"], 0, nama)
            self.assertEqual(self.client.get(reverse(nama), {"sampai": kemarin}).context["total"], 0, nama)
            self.assertEqual(
                self.client.get(reverse(nama), {"dari": hari_ini.isoformat(), "sampai": hari_ini.isoformat()}).context["total"],
                semua.context["total"], nama,
            )

    def test_reports_open_on_today_but_on_everything_for_a_superuser(self):
        import datetime

        from django.utils import timezone

        hari_ini = timezone.localdate()
        Vehicle.objects.filter(nopol="B 1 BRAVO").update(dibuat_pada=timezone.now() - datetime.timedelta(days=3))
        url = reverse("accounts:laporan_penambahan")
        # A superuser: every date, the fields left empty.
        semua = self.client.get(url)
        self.assertEqual((semua.context["f"]["dari"], semua.context["f"]["sampai"]), (None, None))
        self.assertContains(semua, "B 1 BRAVO")
        # Anyone else: today; the vehicle added 3 days ago shows once the dates are emptied.
        pimpinan = User.objects.create_user(username="pimpinan1", password="rahasia-123")
        pimpinan.groups.add(Group.objects.get(name="Pimpinan"))
        self.client.login(username="pimpinan1", password="rahasia-123")
        for nama in (
            "accounts:laporan_pemeriksaan", "accounts:laporan_perbaikan", "accounts:laporan_penambahan",
            "accounts:laporan_rusak",
        ):
            f = self.client.get(reverse(nama)).context["f"]
            self.assertEqual((f["dari"], f["sampai"]), (hari_ini, hari_ini), nama)
        self.assertNotContains(self.client.get(url), "B 1 BRAVO")
        self.assertContains(self.client.get(url, {"dari": "", "sampai": ""}), "B 1 BRAVO")

    def test_reports_export_their_table_to_pdf(self):
        for nama, isi in (
            ("accounts:laporan_pemeriksaan", {}), ("accounts:laporan_perbaikan", {}),
            ("accounts:laporan_penambahan", {}), ("accounts:laporan_rusak", {}),
            ("accounts:laporan_rusak", {"tab": "sparepart"}),
        ):
            halaman = self.client.get(reverse(nama), isi)
            self.assertContains(halaman, "unduh=pdf", msg_prefix=nama)
            self.assertContains(halaman, "Export ke PDF", count=1, msg_prefix=nama)
            pdf = self.client.get(reverse(nama), {**isi, "golongan": "B", "unduh": "pdf"})
            self.assertEqual(pdf["Content-Type"], "application/pdf", nama)
            self.assertTrue(pdf.content.startswith(b"%PDF"), nama)
            self.assertIn(".pdf", pdf["Content-Disposition"], nama)

    def test_laporan_tim_has_no_satuan_filter(self):
        self.assertNotContains(self.client.get(reverse("accounts:laporan_tim")), 'name="satuan"')


class FormTambahMatraTests(TestCase):
    """Form Tambah asks a superadmin the matra; the vehicle keeps it."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        get_user_model().objects.create_superuser(username="root_matra", password="rahasia-123")
        self.client.login(username="root_matra", password="rahasia-123")

    def test_page_offers_the_three_matra(self):
        response = self.client.get(reverse("accounts:form_tambah"))
        for label in ("Matra Darat", "Matra Laut", "Matra Udara"):
            self.assertContains(response, label)
        # The vehicle groups show for Matra Darat only; Laut and Udara are empty.
        self.assertContains(response, """x-show="tab === 'kendaraan' && matra === 'darat'\"""")
        self.assertContains(response, "Belum ada jenis kendaraan untuk matra ini.")

    def test_others_add_for_their_own_matra(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from accounts.models import AkunPublik
        user = akun("anggota_matra", "tim_penambahan_data")
        AkunPublik.objects.update_or_create(user=user, defaults={"matra": "udara"})
        self.client.login(username="anggota_matra", password="rahasia-123")
        self.assertNotContains(self.client.get(reverse("accounts:form_tambah")), "Matra Laut")
        fotos = [SimpleUploadedFile(f"f{i}.gif", TINY_GIF, content_type="image/gif") for i in range(4)]
        self.client.post(
            reverse("fleet:vehicle_create") + "?group=B&matra=laut",
            {"kepemilikan": "organik", "nopol": "B 9 MT", "merek": "Isuzu", "foto": fotos}, HTTP_HX_REQUEST="true",
        )
        self.assertEqual(Vehicle.objects.get(nopol="B 9 MT").matra, "udara")

    def test_vehicle_keeps_the_matra_picked(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        url = reverse("fleet:vehicle_create") + "?group=B&matra=laut"
        self.assertContains(self.client.get(url, HTTP_HX_REQUEST="true"), "matra=laut")
        for nopol, query, matra in (("B 1 MT", "&matra=laut", "laut"), ("B 2 MT", "&matra=angkasa", ""), ("B 3 MT", "", "")):
            fotos = [SimpleUploadedFile(f"f{i}.gif", TINY_GIF, content_type="image/gif") for i in range(4)]
            self.client.post(
                reverse("fleet:vehicle_create") + "?group=B" + query,
                {"kepemilikan": "organik", "nopol": nopol, "merek": "Isuzu", "foto": fotos}, HTTP_HX_REQUEST="true",
            )
            self.assertEqual(Vehicle.objects.get(nopol=nopol).matra, matra)


class LaporanPerTimTests(TestCase):
    """A Ketua Tim's reports hold their own team's work only; a Pimpinan Tim's
    the teams they picked; an Admin's their whole matra; Pimpinan and superusers see everything."""

    def setUp(self):
        from accounts.models import Anggota, BawahanPimpinan, KendaraanRusak, PerbaikanGolonganB

        satuan = Satuan.objects.create(nama="Yon")
        self.ketua = {}
        for n in (1, 2):
            ketua = User.objects.create_user(username=f"ketua{n}", password="rahasia-123")
            ketua.groups.add(Group.objects.get(name="Ketua Tim"))
            node = Anggota.add_root(user=ketua)
            tim = User.objects.create_user(username=f"tim{n}", password="rahasia-123")
            node.add_child(user=tim)
            self.ketua[n] = node
            orang = Laporan.objects.create(akun=tim, nip=str(n), nama=f"Tim {n}", pangkat="P", jabatan="J", satuan=satuan, foto="x.jpg")
            vehicle = Vehicle.objects.create(nopol=f"B {n} TIM", merek="Uji", group_kendaraan="B", ditambahkan_oleh=tim, penambah=orang)
            periksa = PemeriksaanGolonganB.objects.create(
                pemeriksa=orang, vehicle=vehicle, pembagian_kelas="1", eselon_reparasi="1",
                macam_pemeriksaan="tehnis", buku_jalan="ada",
            )
            item = PemeriksaanGolonganBItem.objects.create(pemeriksaan=periksa, nomor=1, nama_alat="Motor", kondisi="RR")
            PerbaikanGolonganB.objects.create(teknisi=orang, item=item, kondisi="B")
            KendaraanRusak.objects.create(vehicle=vehicle, pelapor=orang, alasan="Patah")
        pimpinan = User.objects.create_user(username="pimtim", password="rahasia-123")
        pimpinan.groups.add(Group.objects.get_or_create(name="Pimpinan Ketua Tim")[0])
        BawahanPimpinan.objects.create(pimpinan=pimpinan, ketua=self.ketua[2])
        admin = User.objects.create_user(username="admin1", password="rahasia-123")
        admin.groups.add(Group.objects.get(name="Admin"))
        admin.publik.matra = "darat"  # as the teams, which have none, count for
        admin.publik.save()

    LAPORAN = ("accounts:laporan_pemeriksaan", "accounts:laporan_perbaikan", "accounts:laporan_penambahan", "accounts:laporan_rusak")

    def _nopol(self, username, nama):
        self.client.login(username=username, password="rahasia-123")
        return {baris[1] for baris, _ in self.client.get(reverse(nama)).context["halaman"]}

    def test_each_sees_their_own_teams(self):
        for nama in self.LAPORAN:
            self.assertEqual(self._nopol("ketua1", nama), {"B 1 TIM"}, nama)
            self.assertEqual(self._nopol("ketua2", nama), {"B 2 TIM"}, nama)
            self.assertEqual(self._nopol("pimtim", nama), {"B 2 TIM"}, nama)
            self.assertEqual(self._nopol("admin1", nama), {"B 1 TIM", "B 2 TIM"}, nama)

    def test_admin_sees_their_own_matra_only(self):
        from accounts.models import AkunPublik

        for username, matra in (("ketua1", "darat"), ("ketua2", "udara"), ("admin1", "udara")):
            AkunPublik.objects.update_or_create(user=User.objects.get(username=username), defaults={"matra": matra})
        for nama in self.LAPORAN:
            # Tim members follow their Ketua Tim's matra.
            self.assertEqual(self._nopol("admin1", nama), {"B 2 TIM"}, nama)
        root = User.objects.create_superuser(username="root", password="rahasia-123")
        for nama in self.LAPORAN:
            self.assertEqual(self._nopol("root", nama), {"B 1 TIM", "B 2 TIM"}, nama)

    def test_detail_and_hapus_hold_the_own_team_only(self):
        lain = Vehicle.objects.get(nopol="B 2 TIM")
        self.client.login(username="ketua1", password="rahasia-123")
        detail = self.client.get(reverse("accounts:laporan_pemeriksaan_detail", args=[lain.uuid]))
        self.assertEqual(detail.context["riwayat"], [])
        self.assertEqual(self.client.get(reverse("accounts:laporan_penambahan_detail", args=[lain.uuid])).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("accounts:laporan_hapus", args=["pemeriksaan", lain.uuid])).context["jumlah"], 0,
        )
        self.assertEqual(self.client.get(reverse("accounts:laporan_hapus", args=["penambahan", lain.uuid])).status_code, 404)


class HeaderKeamananTests(TestCase):
    def test_pages_carry_a_content_security_policy(self):
        csp = self.client.get(reverse("accounts:login"))["Content-Security-Policy"]
        for bagian in ("default-src 'self'", "object-src 'none'", "frame-ancestors 'none'", "form-action 'self'"):
            self.assertIn(bagian, csp)
