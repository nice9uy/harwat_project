"""The way from inspection to repair: the vehicle's status, Simpan sent twice,
two technicians on one vehicle, photos of a save that failed.

What someone else does "meanwhile" is done in the middle of the request with a
patch, so the overlap happens every time."""
import datetime
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import golongan, views
from accounts.models import (
    Anggota,
    DraftPerbaikan,
    KendaraanRusak,
    Laporan,
    PekerjaanAktif,
    PemeriksaanGolonganB,
    PemeriksaanGolonganBItem,
    PerbaikanGolonganB,
    Satuan,
)
from accounts.tests_bantu import akun
from accounts.tests_regresi import TINY_GIF
from fleet.models import Vehicle

SIAP = Vehicle.Status.SIAP_PAKAI
RINGAN = Vehicle.Status.PERLU_SERVIS
BERAT = Vehicle.Status.DALAM_PERBAIKAN


def _gif():
    return SimpleUploadedFile("a.gif", TINY_GIF, content_type="image/gif")


class _Alur(TestCase):
    def setUp(self):
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.media = Path(media.name)
        atur = override_settings(MEDIA_ROOT=media.name)
        atur.enable()
        self.addCleanup(atur.disable)
        satuan = Satuan.objects.create(nama="YON UJI")
        ketua = Anggota.add_root(user=akun("ketua", "ketua_tim"))
        self.orang = {}
        for nama, kode in (
            ("pemeriksa", "tim_pemeriksaan"), ("andi", "tim_perbaikan"), ("budi", "tim_perbaikan"),
            ("pelapor", "tim_tidak_layak"),
        ):
            user = akun(nama, kode)
            Anggota.objects.get(pk=ketua.pk).add_child(user=user)
            self.orang[nama] = Laporan.objects.create(
                akun=user, nip=nama, nama=nama.upper(), pangkat="P", jabatan="J", satuan=satuan, foto="x.jpg",
            )
        self.vehicle = Vehicle.objects.create(nopol="B 1 UJI", merek="HINO", group_kendaraan="B")

    def _masuk(self, nama):
        self.client.force_login(self.orang[nama].akun)
        self.client.cookies.pop("messages", None)  # no page was opened to show the earlier ones

    def _status(self):
        return Vehicle.objects.get(pk=self.vehicle.pk).status

    def _pesan(self, response):
        return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]

    def _foto(self):
        """The photo files in storage."""
        return [p for p in self.media.rglob("*") if p.is_file()]

    def _periksa(self, kesimpulan="siap_pakai", kondisi=None, **lain):
        """Send Form Pemeriksaan: every part Baik but those in ``kondisi`` {nomor: kode}."""
        self._masuk("pemeriksa")
        self.client.get(reverse("accounts:pemeriksaan"))
        data = {
            "captcha": self.client.session["laporan_captcha"], "vehicle": self.vehicle.uuid,
            "pembagian_kelas": "2", "eselon_reparasi": "3", "macam_pemeriksaan": "tehnis",
            "kesimpulan": kesimpulan, "keterangan": "catatan umum",
        }
        for nomor in range(1, 41):
            data[f"alat_{nomor}_kondisi"] = (kondisi or {}).get(nomor, "B")
            data[f"alat_{nomor}_keterangan"] = f"catatan {nomor}"
        return self.client.post(reverse("accounts:pemeriksaan"), {**data, **lain})

    def _rusak(self, *nomor, kesimpulan="perlu_perbaikan"):
        """An inspection with these parts Rusak Ringan, older than the double-send window; its items."""
        self._periksa(kesimpulan, {n: "RR" for n in nomor})
        PemeriksaanGolonganB.objects.update(dibuat_pada=timezone.now() - datetime.timedelta(days=1))
        return list(PemeriksaanGolonganB.objects.latest("id").items.filter(nomor__in=nomor))

    def _periksa_langsung(self, kondisi="RR"):
        """Another inspection, straight into the database."""
        hasil = PemeriksaanGolonganB.objects.create(
            pemeriksa=self.orang["pemeriksa"], vehicle=self.vehicle, pembagian_kelas="1", eselon_reparasi="1",
            macam_pemeriksaan="tehnis", kesimpulan="perlu_perbaikan",
        )
        PemeriksaanGolonganBItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Motor", kondisi=kondisi)
        return hasil

    def _baiki(self, nama, items, kondisi="B", keterangan="diganti", **lain):
        self._masuk(nama)
        data = {"vehicle": self.vehicle.uuid, **lain}
        for item in items:
            data |= {
                f"perbaikan_{item.pk}_aktif": "1", f"perbaikan_{item.pk}_kondisi": kondisi,
                f"perbaikan_{item.pk}_keterangan": keterangan,
            }
        return self.client.post(reverse("accounts:perbaikan"), data)

    def _sela(self, kerja):
        """``kerja()`` happens between the check of a repair form and its save."""
        asli = views._clean_perbaikan

        def tengah(*args, **kwargs):
            hasil = asli(*args, **kwargs)
            kerja()
            return hasil
        return mock.patch.object(views, "_clean_perbaikan", tengah)


class StatusTests(_Alur):
    def test_a_declaration_made_while_the_inspection_is_saved_does_not_stay_behind(self):
        form = golongan.GOLONGAN["B"].form
        asli = form.save

        def save(self_form, commit=True):
            lain = Vehicle.objects.get(pk=self.vehicle.pk)
            KendaraanRusak.objects.create(vehicle=lain, pelapor=self.orang["pelapor"], alasan="patah")
            golongan.perbarui_status(lain)
            return asli(self_form, commit=commit)

        with mock.patch.object(form, "save", save):
            self._periksa()
        # The inspection came after the declaration: Siap again.
        self.assertEqual(self._status(), SIAP)

    def test_perbarui_status_compares_with_what_is_stored(self):
        lama = Vehicle.objects.get(pk=self.vehicle.pk)
        Vehicle.objects.filter(pk=lama.pk).update(status=BERAT)
        self.assertEqual(golongan.perbarui_status(lama), SIAP)
        self.assertEqual((self._status(), lama.status), (SIAP, SIAP))

    def test_perbarui_status_of_a_vehicle_deleted_meanwhile(self):
        lama = Vehicle.objects.get(pk=self.vehicle.pk)
        self.vehicle.delete()
        golongan.perbarui_status(lama)
        self.assertFalse(Vehicle.objects.exists())

    def test_inspection_and_status_are_saved_together_or_not_at_all(self):
        with mock.patch.object(golongan, "perbarui_status", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self._periksa("tidak_layak_pakai", {1: "RB"})
        self.assertFalse(PemeriksaanGolonganB.objects.exists())

    def test_repair_and_status_are_saved_together_or_not_at_all(self):
        items = self._rusak(1)
        with mock.patch.object(golongan, "perbarui_status", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self._baiki("andi", items)
        self.assertFalse(PerbaikanGolonganB.objects.exists())


class KirimGandaTests(_Alur):
    def test_the_same_form_twice_is_one_inspection(self):
        for _ in range(2):
            self.assertEqual(self._periksa(alat_1_foto=_gif(), foto_km=_gif(), km_kendaraan="120").status_code, 302)
        self.assertEqual(PemeriksaanGolonganB.objects.count(), 1)
        self.assertEqual(PemeriksaanGolonganBItem.objects.count(), 40)

    def test_a_correction_right_after_is_kept(self):
        self._periksa()
        self._periksa("tidak_layak_pakai", {1: "RB"})
        self.assertEqual(PemeriksaanGolonganB.objects.count(), 2)
        self.assertEqual(PemeriksaanGolonganB.objects.first().kesimpulan, "tidak_layak_pakai")
        self.assertEqual(self._status(), BERAT)

    def test_every_field_counts_as_a_correction(self):
        self._periksa()
        for n, beda in enumerate((
            {"km_kendaraan": "500"}, {"keterangan": "lain"}, {"alat_7_keterangan": "lain"}, {"alat_7_jml": "3"},
            {"alat_7_kondisi": "ADA"}, {"alat_7_foto": _gif()}, {"foto_km": _gif()},
        ), start=2):
            self._periksa(**beda)
            self.assertEqual(PemeriksaanGolonganB.objects.count(), n, beda)

    def test_a_correction_taken_back_is_kept_too(self):
        self._periksa()
        self._periksa("tidak_layak_pakai", {1: "RB"})
        self._periksa()
        self.assertEqual(PemeriksaanGolonganB.objects.count(), 3)
        self.assertEqual(self._status(), SIAP)


class DuaTeknisiTests(_Alur):
    def test_a_part_someone_else_repaired_is_named_not_dropped_silently(self):
        satu, dua = self._rusak(1, 2)
        self._baiki("andi", [satu])
        response = self._baiki("budi", [satu, dua], keterangan="las")
        self.assertEqual(response.status_code, 302)
        (jenis, sukses), (jenis_2, sisa) = self._pesan(response)
        self.assertEqual((jenis, jenis_2), ("success", "warning"))
        self.assertIn("(1 item)", sukses)
        self.assertIn(f"1. {satu.nama_alat}", sisa)
        self.assertIn("ANDI", sisa)
        self.assertNotIn(dua.nama_alat, sisa)
        self.assertEqual(
            sorted(PerbaikanGolonganB.objects.values_list("item__nomor", "teknisi__nama")), [(1, "ANDI"), (2, "BUDI")],
        )
        self.assertEqual(self._status(), SIAP)

    def test_a_later_answer_does_not_undo_anothers_repair(self):
        items = self._rusak(1)
        with self._sela(lambda: PerbaikanGolonganB.objects.create(
            teknisi=self.orang["budi"], item=items[0], kondisi="B",
        )):
            response = self._baiki("andi", items, "RB")
        self.assertEqual(response.status_code, 200)
        self.assertIn("BUDI", response.context["perbaikan_errors"][0])
        self.assertEqual(PerbaikanGolonganB.objects.count(), 1)

    def test_the_form_sent_again_after_it_was_saved_is_a_success(self):
        items = self._rusak(1)
        for _ in range(2):
            response = self._baiki("andi", items)
            self.assertEqual(response.status_code, 302)
        self.assertEqual([j for j, _ in self._pesan(response)], ["success"])
        self.assertEqual(PerbaikanGolonganB.objects.count(), 1)

    def test_an_inspection_made_meanwhile_is_told(self):
        items = self._rusak(1)
        self._masuk("andi")
        self.client.get(reverse("accounts:perbaikan_kendaraan"), {"nopol": self.vehicle.nopol})
        teknisi = self.orang["andi"].akun
        DraftPerbaikan.objects.create(vehicle=self.vehicle, teknisi=teknisi, data={"a": "1"})
        self._periksa_langsung()
        response = self._baiki("andi", items)
        self.assertEqual(response.status_code, 200)
        self.assertIn("pemeriksaan baru", response.context["perbaikan_errors"][0])
        self.assertIn("PEMERIKSA", response.context["perbaikan_errors"][0])
        self.assertFalse(PerbaikanGolonganB.objects.exists())
        # The draft was about parts that are off the list; the work itself isn't done.
        self.assertFalse(DraftPerbaikan.objects.exists())
        self.assertTrue(PekerjaanAktif.objects.filter(user=teknisi).exists())
        self.assertEqual(response.context["nopol"], self.vehicle.nopol)

    def test_nothing_left_to_repair_ends_the_work(self):
        items = self._rusak(1)
        self._masuk("andi")
        self.client.get(reverse("accounts:perbaikan_kendaraan"), {"nopol": self.vehicle.nopol})
        self._baiki("budi", items)
        self.assertEqual(self._baiki("andi", items, keterangan="las").status_code, 200)
        self.assertFalse(PekerjaanAktif.objects.filter(user=self.orang["andi"].akun).exists())

    def test_an_inspection_saved_between_check_and_save_is_seen(self):
        items = self._rusak(1)
        with self._sela(self._periksa_langsung):
            response = self._baiki("andi", items)
        self.assertEqual(response.status_code, 200)
        self.assertIn("pemeriksaan baru", response.context["perbaikan_errors"][0])
        self.assertFalse(PerbaikanGolonganB.objects.exists())

    def test_a_deleted_inspection_is_told(self):
        items = self._rusak(1)
        PemeriksaanGolonganB.objects.all().delete()
        response = self._baiki("andi", items)
        self.assertEqual(response.status_code, 200)
        self.assertIn("dihapus", response.context["perbaikan_errors"][0])

    def test_an_inspection_deleted_between_check_and_save_is_told(self):
        self._rusak(3)  # an older one stays
        items = self._rusak(1)
        with self._sela(lambda: PemeriksaanGolonganB.objects.latest("id").delete()):
            response = self._baiki("andi", items)
        self.assertEqual(response.status_code, 200)
        self.assertIn("dihapus", response.context["perbaikan_errors"][0])

    def test_nothing_opened_still_asks_for_one_item(self):
        self._rusak(1)
        response = self._baiki("andi", [])
        self.assertIn("Pilih minimal satu item", response.context["perbaikan_errors"][0])

    def test_parts_of_another_vehicle_and_parts_that_are_fine_are_refused(self):
        self._rusak(1)
        baik = PemeriksaanGolonganBItem.objects.get(nomor=2)
        response = self._baiki("andi", [baik])
        self.assertIn("tidak perlu diperbaiki", response.context["perbaikan_errors"][0])
        items = list(PemeriksaanGolonganBItem.objects.filter(nomor=1))
        self.vehicle = Vehicle.objects.create(nopol="B 2 UJI", merek="HINO", group_kendaraan="B")
        self.assertEqual(self._baiki("andi", items).status_code, 200)
        self.assertFalse(PerbaikanGolonganB.objects.exists())


class FotoGagalTests(_Alur):
    """A save that fails halfway leaves no photo files behind."""

    def _gagal_di(self, model, ke):
        """``model``.save fails the ``ke``-th time, once the photos are stored."""
        asli, hitung = model.save, []

        def save(objek, *args, **kwargs):
            asli(objek, *args, **kwargs)
            hitung.append(1)
            if len(hitung) == ke:
                raise RuntimeError("gagal")
        return mock.patch.object(model, "save", save)

    def test_inspection(self):
        with self._gagal_di(PemeriksaanGolonganBItem, 3), self.assertRaisesMessage(RuntimeError, "gagal"):
            self._periksa(foto_km=_gif(), alat_1_foto=[_gif(), _gif()], alat_3_foto=_gif())
        self.assertFalse(PemeriksaanGolonganB.objects.exists())
        self.assertEqual(self._foto(), [])

    def test_repair_keeps_the_photos_that_were_there(self):
        self._periksa("perlu_perbaikan", {1: "RR", 2: "RR"}, alat_1_foto=_gif())
        items = list(PemeriksaanGolonganBItem.objects.filter(nomor__in=(1, 2)))
        ada = self._foto()
        self.assertEqual(len(ada), 1)
        with self._gagal_di(PerbaikanGolonganB, 2), self.assertRaisesMessage(RuntimeError, "gagal"):
            self._baiki("andi", items, **{f"perbaikan_{i.pk}_foto": _gif() for i in items})
        self.assertFalse(PerbaikanGolonganB.objects.exists())
        self.assertEqual(self._foto(), ada)

    def test_declaration(self):
        self._masuk("pelapor")
        with self._gagal_di(KendaraanRusak, 1), self.assertRaisesMessage(RuntimeError, "gagal"):
            self.client.post(reverse("accounts:rusak"), {
                "vehicle": self.vehicle.uuid, "alasan": "patah", "rusak_foto": _gif(),
            })
        self.assertEqual(self._foto(), [])

    def test_storage_that_fails_to_delete_does_not_hide_the_error(self):
        with (
            self._gagal_di(PemeriksaanGolonganBItem, 1),
            mock.patch("django.core.files.storage.FileSystemStorage.delete", side_effect=OSError("penyimpanan mati")),
            self.assertLogs("fleet.images", "ERROR"),
            self.assertRaisesMessage(RuntimeError, "gagal"),
        ):
            self._periksa(alat_1_foto=_gif())

    def test_a_save_that_succeeds_keeps_its_photos(self):
        self._periksa(foto_km=_gif(), alat_1_foto=[_gif(), _gif()])
        self.assertEqual(len(self._foto()), 3)


class AdminTests(_Alur):
    """The vehicle's status follows what is changed in Django admin."""

    def setUp(self):
        super().setUp()
        self.root = akun("root", "superuser")

    def _hapus(self, objek):
        self.client.force_login(self.root)
        nama = objek._meta.model_name
        self.client.post(reverse(f"admin:accounts_{nama}_delete", args=[objek.pk]), {"post": "yes"})
        self.assertFalse(type(objek).objects.filter(pk=objek.pk).exists())

    def test_deleting_an_inspection(self):
        self._periksa("tidak_layak_pakai", {1: "RB"})
        self.assertEqual(self._status(), BERAT)
        self._hapus(PemeriksaanGolonganB.objects.get())
        self.assertEqual(self._status(), SIAP)

    def test_deleting_several_at_once(self):
        self._periksa("tidak_layak_pakai", {1: "RB"})
        self.client.force_login(self.root)
        self.client.post(reverse("admin:accounts_pemeriksaangolonganb_changelist"), {
            "action": "delete_selected", "_selected_action": [PemeriksaanGolonganB.objects.get().pk], "post": "yes",
        })
        self.assertFalse(PemeriksaanGolonganB.objects.exists())
        self.assertEqual(self._status(), SIAP)

    def test_deleting_a_repair_and_a_part(self):
        items = self._rusak(1)
        self._baiki("andi", items)
        self.assertEqual(self._status(), SIAP)
        self._hapus(PerbaikanGolonganB.objects.get())
        self.assertEqual(self._status(), RINGAN)
        PemeriksaanGolonganB.objects.update(kesimpulan="siap_pakai")
        self._hapus(items[0])
        self.assertEqual(self._status(), SIAP)

    def test_deleting_a_declaration(self):
        pernyataan = KendaraanRusak.objects.create(vehicle=self.vehicle, pelapor=self.orang["pelapor"], alasan="x")
        golongan.perbarui_status(self.vehicle)
        self.assertEqual(self._status(), BERAT)
        self._hapus(pernyataan)
        self.assertEqual(self._status(), SIAP)

    def test_changing_a_part(self):
        self._periksa()
        item = PemeriksaanGolonganBItem.objects.get(nomor=1)
        self.client.force_login(self.root)
        response = self.client.post(reverse("admin:accounts_pemeriksaangolonganbitem_change", args=[item.pk]), {
            "pemeriksaan": item.pemeriksaan_id, "nomor": "1", "nama_alat": item.nama_alat, "kondisi": "RB",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._status(), RINGAN)

    def test_moving_a_declaration_refreshes_both_vehicles(self):
        lain = Vehicle.objects.create(nopol="B 2 UJI", merek="HINO", group_kendaraan="B")
        pernyataan = KendaraanRusak.objects.create(vehicle=self.vehicle, pelapor=self.orang["pelapor"], alasan="x")
        golongan.perbarui_status(self.vehicle)
        self.client.force_login(self.root)
        self.client.post(reverse("admin:accounts_kendaraanrusak_change", args=[pernyataan.pk]), {
            "vehicle": lain.pk, "pelapor": pernyataan.pelapor_id, "alasan": "x",
        })
        lain.refresh_from_db()
        self.assertEqual((self._status(), lain.status), (SIAP, BERAT))

    def test_every_group_is_covered(self):
        from django.contrib import admin
        for cfg in golongan.GOLONGAN.values():
            for model in (cfg.pemeriksaan_model, cfg.item_model, cfg.perbaikan_model):
                # The path to the vehicle is valid for the model it is on.
                self.assertEqual(
                    admin.site._registry[model]._id_kendaraan(model.objects.all()), set(), model,
                )


class KeteranganKesimpulanTests(_Alur):
    """Not Siap Pakai with every part Baik: only the Keterangan can say why."""

    def test_asks_for_the_reason(self):
        for kesimpulan in ("perlu_perbaikan", "tidak_layak_pakai"):
            response = self._periksa(kesimpulan, {2: "ADA"}, keterangan="  ")
            self.assertEqual(response.status_code, 200)
            self.assertIn("isi Keterangan", " ".join(response.context["pemeriksaan_form"].daftar_galat))
        self.assertFalse(PemeriksaanGolonganB.objects.exists())

    def test_the_reason_or_a_damaged_part_or_siap_pakai_is_enough(self):
        self.assertEqual(self._periksa("tidak_layak_pakai", keterangan="Rangka retak").status_code, 302)
        self.assertEqual(self._periksa("tidak_layak_pakai", {1: "TA"}, keterangan="").status_code, 302)
        self.assertEqual(self._periksa(keterangan="").status_code, 302)

    def test_the_page_checks_it_before_sending(self):
        # A form sent back by the server has lost its photos.
        self._masuk("pemeriksa")
        self.assertContains(self.client.get(reverse("accounts:pemeriksaan")), "if (this.kurangAlasan())")
