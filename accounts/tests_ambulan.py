"""Ambulan, Eskavator and Pemadam: RANSUS kinds inspected with their own paper form
(equipment list, Sat and Jumlah Riil printed) on the RANSUS tables."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts import golongan
from accounts.models import Laporan, PemeriksaanRansus, PemeriksaanRansusItem, Satuan
from accounts.pemeriksaan import (
    AMBULAN_BAWAAN, ESKAVATOR_BAWAAN, KOMPONEN_AMBULAN_BERNOMOR, KOMPONEN_ESKAVATOR_BERNOMOR,
    KOMPONEN_PEMADAM_BERNOMOR, KOMPONEN_RANSUS_BERNOMOR, PEMADAM_BAWAAN,
)
from fleet.models import Vehicle


def _data(vehicle, alat=KOMPONEN_AMBULAN_BERNOMOR, **overrides):
    data = {
        "vehicle": vehicle.uuid, "km_mil": "1200", "km_berfungsi": "ya", "jam_mesin": "",
        "jam_mesin_berfungsi": "tidak", "buku_pemeliharaan": "ada", "kondisi_ranmor": "jalan",
        "macam_pemeriksaan": "tehnis", "kesimpulan": "siap_pakai",
    }
    for nomor, _ in alat:
        data[f"alat_{nomor}_kondisi"] = "ADA"
    data.update(overrides)
    return data


class AmbulanTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        self.ambulan = Vehicle.objects.create(nopol="AM 01", merek="Hiace", group_kendaraan="ransus", jenis_ransus="ambulan")
        self.pemadam = Vehicle.objects.create(nopol="PM 01", merek="Hino", group_kendaraan="ransus", jenis_ransus="pemadam")

    def test_ambulan_has_its_own_checklist(self):
        self.assertEqual(len(KOMPONEN_AMBULAN_BERNOMOR), 26)
        self.assertEqual(KOMPONEN_AMBULAN_BERNOMOR[3], (4, "Ban Utama, Ban Cadangan & Ganjal Ban"))
        self.assertEqual(AMBULAN_BAWAAN[4], ["Set", 5])
        self.assertEqual(golongan.kode_form(self.ambulan), "ambulan")
        self.assertIs(golongan.for_vehicle(self.ambulan).pemeriksaan_model, PemeriksaanRansus)
        # A RANSUS of no kind (from before) keeps the RANSUS list.
        lama = Vehicle.objects.create(nopol="RS 09", merek="Lama", group_kendaraan="ransus")
        self.assertEqual(golongan.kode_form(lama), "ransus")
        self.assertEqual(golongan.for_vehicle(lama).form.alat, KOMPONEN_RANSUS_BERNOMOR)
        lookup = self.client.get(reverse("fleet:vehicle_lookup"), {"nopol": "AM 01"}).json()
        self.assertEqual((lookup["group_kode"], lookup["form_kode"]), ("ransus", "ambulan"))
        response = self.client.get(reverse("accounts:pemeriksaan_checklist", args=["ambulan"]))
        for text in ("I. Kendaraan &amp; Mesin (Vehicle System)", "C. Kabin Medis &amp; Diagnostik",
                     "Spine Board &amp; Head Immobilizer", 'name="alat_4_sat" maxlength="30" placeholder="bh / set" value="Set"',
                     'name="alat_4_riil" min="0" inputmode="numeric" value="5"', 'name="alat_26_kondisi" value="TA"'):
            self.assertContains(response, text)
        self.assertContains(response, 'name="alat_1_kondisi" value="B"')
        self.assertNotContains(response, 'name="alat_27_kondisi"')
        # The RANSUS list has no printed values.
        ransus = self.client.get(reverse("accounts:pemeriksaan_checklist", args=["ransus"]))
        self.assertContains(ransus, "Saringan Rotan")
        self.assertNotContains(ransus, 'value="Set"')

    def test_form_saves_on_the_ransus_tables(self):
        cfg = golongan.for_vehicle(self.ambulan)
        form = cfg.form(_data(self.ambulan, alat_4_sat="Set", alat_4_riil="5", alat_4_nyata="4",
                              alat_4_kondisi="RR", alat_4_keterangan="ban cadangan gundul"))
        self.assertTrue(form.is_valid(), form.errors)
        bio = Laporan.objects.create(
            nip="1", nama="N", pangkat="P", jabatan="J", satuan=Satuan.objects.create(nama="S"), foto="laporan/x.jpg",
        )
        hasil = form.save(commit=False)
        hasil.pemeriksa = bio
        hasil.save()
        for item in form.cleaned_items:
            item.pop("fotos")
            cfg.item_model.objects.create(pemeriksaan=hasil, **item)
        self.assertEqual(PemeriksaanRansusItem.objects.count(), 26)
        ban = hasil.items.get(nomor=4)
        self.assertEqual((ban.nama_alat, ban.satuan, ban.jumlah_riil, ban.jumlah_nyata, ban.kondisi),
                         ("Ban Utama, Ban Cadangan & Ganjal Ban", "Set", 5, 4, "RR"))
        self.assertEqual(self.ambulan.pemeriksaan_ransus.count(), 1)
        self.assertTrue(cfg.form(_data(self.ambulan, alat_1_kondisi="B")).is_valid())
        # The form takes only an Ambulan.
        self.assertIn("vehicle", cfg.form(_data(self.pemadam)).errors)

    def test_eskavator_has_its_own_checklist(self):
        eskavator = Vehicle.objects.create(nopol="EK 01", merek="Komatsu", group_kendaraan="ransus", jenis_ransus="eskavator")
        self.assertEqual(len(KOMPONEN_ESKAVATOR_BERNOMOR), 26)
        self.assertEqual(KOMPONEN_ESKAVATOR_BERNOMOR[7], (8, "Hydraulic Cylinder (Boom, Arm, Bucket)"))
        self.assertEqual(ESKAVATOR_BAWAAN[8], ["Set", 3])
        self.assertEqual(ESKAVATOR_BAWAAN[26], ["Buah", 1])
        self.assertEqual(golongan.kode_form(eskavator), "eskavator")
        response = self.client.get(reverse("accounts:pemeriksaan_checklist", args=["eskavator"]))
        for text in ("III. Undercarriage &amp; Cabin System", "A. Undercarriage (Track Group)",
                     "Palu Pemecah Kaca (Emergency Hammer)", 'name="alat_8_riil" min="0" inputmode="numeric" value="3"',
                     'name="alat_26_kondisi" value="B"', 'name="alat_26_kondisi" value="TA"'):
            self.assertContains(response, text)
        self.assertNotContains(response, 'name="alat_27_kondisi"')
        cfg = golongan.for_vehicle(eskavator)
        self.assertTrue(cfg.form(_data(eskavator, KOMPONEN_ESKAVATOR_BERNOMOR, alat_1_kondisi="B")).is_valid())
        self.assertIn("vehicle", cfg.form(_data(self.ambulan, KOMPONEN_ESKAVATOR_BERNOMOR)).errors)

    def test_pemadam_has_its_own_checklist(self):
        self.assertEqual(len(KOMPONEN_PEMADAM_BERNOMOR), 68)
        self.assertEqual(KOMPONEN_PEMADAM_BERNOMOR[0], (1, 'Selang Penyalur (Fire Hose) 2½" x 20 M'))
        self.assertEqual(KOMPONEN_PEMADAM_BERNOMOR[-1], (68, "Kaca Depan & Kaca Pintu (Power Window)"))
        self.assertEqual((PEMADAM_BAWAAN[1], PEMADAM_BAWAAN[19], PEMADAM_BAWAAN[57]), (["Roll", 20], ["Jeriken", 2], ["Set", 7]))
        self.assertEqual(golongan.kode_form(self.pemadam), "pemadam")
        response = self.client.get(reverse("accounts:pemeriksaan_checklist", args=["pemadam"]))
        for text in ("VI. Sistem Kontrol, Rem &amp; Kelistrikan", "C. Peralatan Penyelamatan Manual &amp; Pendukung",
                     'name="alat_19_sat" maxlength="30" placeholder="bh / set" value="Jeriken"',
                     'name="alat_68_kondisi" value="B"', 'name="alat_68_kondisi" value="TA"'):
            self.assertContains(response, text)
        self.assertNotContains(response, 'name="alat_69_kondisi"')
        cfg = golongan.for_vehicle(self.pemadam)
        self.assertTrue(cfg.form(_data(self.pemadam, KOMPONEN_PEMADAM_BERNOMOR, alat_1_kondisi="B")).is_valid())
        self.assertIn("vehicle", cfg.form(_data(self.ambulan, KOMPONEN_PEMADAM_BERNOMOR)).errors)
