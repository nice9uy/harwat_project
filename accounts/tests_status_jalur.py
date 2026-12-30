"""The vehicle's status and group stay true whichever way the vehicle itself is
changed: Django admin, or a group change while an inspection is being saved."""
from unittest import mock

from django.urls import reverse

from accounts import golongan
from accounts.models import PemeriksaanGolonganB
from accounts.tests_alur_pemeriksaan import BERAT, RINGAN, SIAP, _Alur
from accounts.tests_bantu import akun
from fleet.models import Vehicle


class AdminKendaraanTests(_Alur):
    def setUp(self):
        super().setUp()
        self.root = akun("root", "superuser")
        self.url = reverse("admin:fleet_vehicle_change", args=[self.vehicle.pk])

    def _isi(self):
        """What the admin's page of the vehicle would send."""
        self.client.force_login(self.root)
        form = self.client.get(self.url).context["adminform"].form
        isi = {nama: form[nama].value() for nama in form.fields}
        return {k: "" if v is None else v for k, v in isi.items()} | {"fotos-TOTAL_FORMS": 0, "fotos-INITIAL_FORMS": 0}

    def _kirim(self, isi):
        self.client.force_login(self.root)
        self.assertEqual(self.client.post(self.url, isi).status_code, 302)
        self.vehicle.refresh_from_db()

    def test_a_page_opened_before_the_inspection_keeps_its_status(self):
        isi = self._isi()
        self._rusak(1)
        self._kirim({**isi, "merek": "ISUZU"})
        self.assertEqual((self.vehicle.merek, self.vehicle.status), ("ISUZU", RINGAN))

    def test_an_inspection_saved_in_the_middle_keeps_status_and_group(self):
        from fleet.admin import VehicleAdmin

        isi = self._isi()
        asli = VehicleAdmin.save_model

        def sela(*args, **kwargs):
            golongan.perbarui_status(self._periksa_langsung().vehicle)
            return asli(*args, **kwargs)

        with mock.patch.object(VehicleAdmin, "save_model", sela):
            self._kirim({**isi, "merek": "ISUZU", "group_kendaraan": "diesel"})
        self.assertEqual(
            (self.vehicle.merek, self.vehicle.status, self.vehicle.group_kendaraan), ("ISUZU", RINGAN, "B"))

    def test_the_status_is_not_set_by_hand(self):
        self._rusak(1)
        isi = self._isi()
        self._kirim({**isi, "status": SIAP})
        self.assertEqual(self.vehicle.status, RINGAN)

    def test_a_status_gone_wrong_is_put_right(self):
        self._rusak(1)
        Vehicle.objects.update(status=BERAT)
        self._kirim(self._isi())
        self.assertEqual(self.vehicle.status, RINGAN)

    def test_the_group_is_locked_once_inspected(self):
        self._kirim({**self._isi(), "group_kendaraan": "bermotor"})
        self.assertEqual(self.vehicle.group_kendaraan, "bermotor")
        self._kirim({**self._isi(), "group_kendaraan": "B"})
        self._rusak(1)
        self._kirim({**self._isi(), "group_kendaraan": "diesel"})
        self.assertEqual((self.vehicle.group_kendaraan, self.vehicle.status), ("B", RINGAN))

    def test_a_new_vehicle_is_siap(self):
        self.client.force_login(self.root)
        isi = self._isi() | {"nopol": "B 2 UJI", "status": BERAT}
        self.assertEqual(self.client.post(reverse("admin:fleet_vehicle_add"), isi).status_code, 302)
        self.assertEqual(Vehicle.objects.get(nopol="B 2 UJI").status, SIAP)


class GroupBergantiTests(_Alur):
    """While the photos of an inspection are being worked on, the vehicle ..."""

    def _periksa_sambil(self, kerja):
        form = golongan.GOLONGAN["B"].form
        asli = form.save

        def save(*args, **kwargs):
            kerja()
            return asli(*args, **kwargs)

        with mock.patch.object(form, "save", save):
            return self._periksa("tidak_layak_pakai", {1: "RB"})

    def test_moves_to_another_group(self):
        jawaban = self._periksa_sambil(lambda: Vehicle.objects.update(group_kendaraan="bermotor"))
        self.assertContains(jawaban, "Scan ulang QR Code")
        self.assertFalse(PemeriksaanGolonganB.objects.exists())
        self.assertEqual(self._foto(), [])

    def test_is_deleted(self):
        jawaban = self._periksa_sambil(lambda: Vehicle.objects.all().delete())
        self.assertContains(jawaban, "sudah dihapus")
        self.assertFalse(PemeriksaanGolonganB.objects.exists())

    def test_is_edited_otherwise(self):
        self._periksa_sambil(lambda: Vehicle.objects.update(merek="ISUZU"))
        self.assertEqual(self._status(), BERAT)
