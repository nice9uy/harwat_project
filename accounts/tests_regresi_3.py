"""Regression tests for the third review: writes that overlap, backups made
while people work, photos replaced by an unreadable one, API password guessing.

The other user's write is made in the middle of the request (the form's
is_valid(), a helper) with a patch, so the overlap happens every time."""
import io
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import CommandError
from django.db import connection, connections
from django.db.models import CASCADE
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.datastructures import MultiValueDict
from django_bolt.testing import TestClient
from PIL import Image

from accounts import backup, batas_login, form_group, golongan, laporan_hapus, roles, vpn_utils
from accounts.api import api
from accounts.forms import UserCreateForm, UserEditForm, VpnForm, angka_bulat
from accounts.models import (
    AksesFormTambah,
    AkunPublik,
    AktivitasMencurigakan,
    Anggota,
    DraftPemeriksaan,
    DraftPerbaikan,
    GagalLogin,
    KendaraanRusak,
    Laporan,
    PemeriksaanRantis,
    PemeriksaanRantisItem,
    PerbaikanRantis,
    Satuan,
    VpnPeer,
)
from fleet.forms import VehicleForm
from fleet.models import NonKendaraan, Vehicle, VehiclePhoto

PENUH = 2147483647  # the most a PositiveIntegerField holds on PostgreSQL


def _jpg(terpotong=False, nama="baru.jpg"):
    isi = io.BytesIO()
    Image.effect_noise((200, 200), 90).convert("RGB").save(isi, "JPEG")
    data = isi.getvalue()
    return SimpleUploadedFile(nama, data[:len(data) // 2] if terpotong else data, content_type="image/jpeg")


def _di_tengah(kelas, sela):
    """Patch ``kelas``.is_valid so that ``sela()`` runs right after it said yes."""
    asli = kelas.is_valid

    def is_valid(form):
        sah = asli(form)
        if sah:
            sela()
        return sah
    return mock.patch.object(kelas, "is_valid", is_valid)


class _Data:
    def _siapkan(self):
        self.satuan = Satuan.objects.create(nama="YON UJI")
        self.root = User.objects.create_superuser("root", password="x")
        self.ketua = self._ketua("ketua1")
        self.node = Anggota.objects.get(user=self.ketua)
        self.client.force_login(self.root)

    def _ketua(self, nama):
        user = User.objects.create_user(nama, password="x")
        user.groups.add(Group.objects.get(name=roles.GROUP_NAMES[roles.KETUA_TIM]))
        Anggota.add_root(user=user)
        AkunPublik.objects.filter(user=user).update(matra="darat", satuan=self.satuan)
        return user

    def _anggota(self, nama, kode, node=None):
        user = User.objects.create_user(nama, password="x")
        user.groups.add(Group.objects.get(name=roles.GROUP_NAMES[kode]))
        Anggota.objects.get(pk=(node or self.node).pk).add_child(user=user)
        user.lap = Laporan.objects.create(
            akun=user, nip=nama, nama=nama, pangkat="P", jabatan="J", satuan=self.satuan, foto="x.jpg",
        )
        return user


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class EditKendaraanTests(_Data, TestCase):
    def setUp(self):
        self._siapkan()
        self.tim = self._anggota("tim1", "tim_tidak_layak")
        self.vehicle = self._kendaraan("B 1 UJI", "rantis")

    def _kendaraan(self, nopol, group):
        vehicle = Vehicle.objects.create(nopol=nopol, merek="MAUNG", group_kendaraan=group)
        for i in range(4):
            VehiclePhoto.objects.create(vehicle=vehicle, image=ContentFile(b"lama", name=f"sisi{i}.jpg"))
        return vehicle

    def _ubah(self, vehicle=None, **data):
        vehicle = vehicle or self.vehicle
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("fleet:vehicle_update", args=[vehicle.uuid]), {
                "nopol": vehicle.nopol, "merek": "MAUNG BARU", "no_chasis": "C", "no_mesin": "M",
                "kepemilikan": Vehicle.Kepemilikan.values[0], **data,
            })

    def test_a_status_set_meanwhile_is_kept(self):
        def dinyatakan_rusak():
            KendaraanRusak.objects.create(vehicle=self.vehicle, pelapor=self.tim.lap, alasan="x")
            golongan.perbarui_status(Vehicle.objects.get(pk=self.vehicle.pk))

        with _di_tengah(VehicleForm, dinyatakan_rusak):
            self.assertEqual(self._ubah().status_code, 302)
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.merek, "MAUNG BARU")
        self.assertEqual(self.vehicle.status, Vehicle.Status.DALAM_PERBAIKAN)

    def test_a_vehicle_inspected_meanwhile_stays_in_its_group(self):
        lama, baru = Vehicle.ANAK_RANUM[:2]
        vehicle = self._kendaraan("B 2 UJI", lama)
        model = golongan.GOLONGAN[lama].pemeriksaan_model
        with _di_tengah(VehicleForm, lambda: model.objects.create(vehicle=vehicle, pemeriksa=self.tim.lap)):
            self.assertEqual(self._ubah(vehicle, group_kendaraan=str(baru)).status_code, 302)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.group_kendaraan, lama)

    def test_an_uninspected_vehicle_can_still_change_group(self):
        lama, baru = Vehicle.ANAK_RANUM[:2]
        vehicle = self._kendaraan("B 3 UJI", lama)
        self._ubah(vehicle, group_kendaraan=str(baru))
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.group_kendaraan, baru)

    def test_a_nopol_taken_meanwhile_is_told(self):
        with _di_tengah(VehicleForm, lambda: Vehicle.objects.create(nopol="B 9 UJI", merek="X")):
            response = self._ubah(nopol="B 9 UJI")
        self.assertContains(response, "No. Registrasi ini sudah terdaftar.")
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.nopol, "B 1 UJI")

    def test_an_unreadable_photo_leaves_the_old_one(self):
        foto = self.vehicle.fotos.order_by("pk").first()
        response = self._ubah(foto_1=_jpg(terpotong=True))
        self.assertContains(response, "tidak bisa dibaca")
        self.assertEqual(VehiclePhoto.objects.get(pk=foto.pk).image.name, foto.image.name)
        self.assertTrue(default_storage.exists(foto.image.name))

    def test_a_failed_save_leaves_the_old_photo(self):
        foto = self.vehicle.fotos.order_by("pk").first()
        with mock.patch.object(VehiclePhoto, "save", side_effect=OSError("penyimpanan mati")), \
                self.assertRaises(OSError):
            self._ubah(foto_1=_jpg())
        self.assertTrue(default_storage.exists(foto.image.name))

    def test_a_replaced_photo_is_removed(self):
        foto = self.vehicle.fotos.order_by("pk").first()
        self.assertEqual(self._ubah(foto_1=_jpg()).status_code, 302)
        baru = VehiclePhoto.objects.get(pk=foto.pk)
        self.assertNotEqual(baru.image.name, foto.image.name)
        self.assertTrue(default_storage.exists(baru.image.name))
        self.assertFalse(default_storage.exists(foto.image.name))


class AngkaTests(_Data, TestCase):
    def test_only_whole_numbers_the_column_holds(self):
        for teks, nilai in (("0", 0), ("12", 12), (str(PENUH), PENUH)):
            self.assertEqual(angka_bulat(teks), nilai, teks)
        for teks in ("", "-1", "1.5", "²", "٣", "abc", str(PENUH + 1), "9" * 5000):
            self.assertIsNone(angka_bulat(teks), teks[:20])

    def test_inspection_forms_refuse_them(self):
        for kode, kolom in (("B", "jml"), ("rantis", "riil"), ("rantis", "nyata")):
            kelas = golongan.GOLONGAN[kode].form
            nomor = kelas.alat[0][0]
            for teks in ("²", "9999999999"):
                form = kelas({f"alat_{nomor}_{kolom}": teks}, MultiValueDict())
                self.assertFalse(form.is_valid())
                self.assertIn("harus angka 0 atau lebih", str(form.non_field_errors()), (kode, kolom, teks))

    def test_repair_form_refuses_them(self):
        from accounts.views import _clean_perbaikan

        item = mock.Mock(pk=1, nomor=1, nama_alat="Aki")
        for teks in ("²", "9999999999"):
            data = {"perbaikan_1_aktif": "1", "perbaikan_1_kondisi": "B", "perbaikan_1_jml": teks}
            _, errors = _clean_perbaikan(data, mock.Mock(getlist=lambda n: []), [item], [("B", "Baik")], True)
            self.assertEqual(len(errors), 1, teks)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class KirimGandaTests(_Data, TestCase):
    def setUp(self):
        self._siapkan()
        self.vehicle = Vehicle.objects.create(nopol="R 1 UJI", merek="MAUNG", group_kendaraan="rantis")

    def test_the_same_declaration_sent_twice_counts_once(self):
        self.client.force_login(self._anggota("tim1", "tim_tidak_layak"))
        url = reverse("accounts:rusak")
        for alasan in ("Rangka patah", "Rangka patah", "Mesin terbakar"):
            response = self.client.post(url, {"vehicle": str(self.vehicle.uuid), "alasan": alasan})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(
            sorted(KendaraanRusak.objects.values_list("alasan", flat=True)), ["Mesin terbakar", "Rangka patah"],
        )

    def test_a_late_autosave_does_not_bring_the_inspection_draft_back(self):
        tim = self._anggota("tim1", "tim_pemeriksaan")
        self.client.force_login(tim)
        url = reverse("accounts:pemeriksaan_draft", args=[self.vehicle.uuid])
        kirim = lambda: self.client.post(url, "{}", content_type="application/json")  # noqa: E731
        self.assertEqual(kirim().status_code, 200)
        self.assertEqual(DraftPemeriksaan.objects.count(), 1)
        DraftPemeriksaan.objects.all().delete()
        hasil = PemeriksaanRantis.objects.create(vehicle=self.vehicle, pemeriksa=tim.lap)
        self.assertEqual(kirim().status_code, 200)
        self.assertEqual(DraftPemeriksaan.objects.count(), 0)
        # A later inspection is a new one: its draft is kept.
        PemeriksaanRantis.objects.filter(pk=hasil.pk).update(dibuat_pada="2026-01-01T00:00Z")
        kirim()
        self.assertEqual(DraftPemeriksaan.objects.count(), 1)

    def test_a_late_autosave_does_not_bring_the_repair_draft_back(self):
        tim = self._anggota("tim1", "tim_perbaikan")
        self.client.force_login(tim)
        hasil = PemeriksaanRantis.objects.create(vehicle=self.vehicle, pemeriksa=tim.lap)
        a, b = (
            PemeriksaanRantisItem.objects.create(pemeriksaan=hasil, nomor=i, nama_alat=f"Alat {i}", kondisi="RB")
            for i in (1, 2)
        )
        PerbaikanRantis.objects.create(teknisi=tim.lap, item=a, kondisi="B", keterangan="diganti")

        def kirim(item):
            self.client.post(
                reverse("accounts:perbaikan_draft", args=[self.vehicle.uuid]),
                {f"perbaikan_{item.pk}_aktif": "1", f"perbaikan_{item.pk}_kondisi": "B",
                 f"perbaikan_{item.pk}_keterangan": "diganti"}, content_type="application/json",
            )
            return DraftPerbaikan.objects.count()
        self.assertEqual(kirim(a), 0)
        self.assertEqual(kirim(b), 1)  # the next part's repair is saved as ever


class FormGroupTests(_Data, TestCase):
    def setUp(self):
        self._siapkan()
        AksesFormTambah.objects.create(user=self.ketua, form=["B"])

    def _tambah(self, *kode):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.post(
                reverse("accounts:form_group_tambah", args=[self.ketua.publik.uuid]), {"kode": kode},
            )
        self.assertEqual(response.status_code, 204)
        return len(ctx)

    def test_queries_do_not_grow_with_the_team(self):
        self._anggota("d0", "tim_penambahan_data")
        sedikit = self._tambah("jeep")
        for i in range(1, 6):
            self._anggota(f"d{i}", "tim_penambahan_data")
        self.assertEqual(self._tambah("ranpur"), sedikit)
        for akses in AksesFormTambah.objects.all():
            self.assertEqual(akses.form, ["B", "jeep", "ranpur"], akses.user)
        self.assertEqual(AksesFormTambah.objects.count(), 7)

    def test_a_members_own_setting_is_changed_not_replaced(self):
        d0 = self._anggota("d0", "tim_penambahan_data")
        AksesFormTambah.objects.create(user=d0, form=["diesel", "jeep"])
        self._tambah("ranpur")
        self.assertEqual(AksesFormTambah.objects.get(user=d0).form, ["diesel", "jeep", "ranpur"])
        form_group._ubah(d0, Anggota.objects.get(user=d0), [], ["jeep"], tambah=False)
        self.assertEqual(AksesFormTambah.objects.get(user=d0).form, ["diesel", "ranpur"])
        self.assertEqual(AksesFormTambah.objects.get(user=self.ketua).form, ["B", "ranpur"])


class BentrokTests(_Data, TestCase):
    """The loser of two overlapping saves gets a message, not a 500."""

    def setUp(self):
        self._siapkan()

    def test_username_taken_meanwhile(self):
        data = {"username": "Baru", "matra": "darat", "satuan": self.satuan.pk}
        for url, keanggotaan in (
            (reverse("accounts:user_create"), "admin"),
            (reverse("accounts:anggota_tim_tambah", args=[self.node.uuid]), "tim_perbaikan"),
        ):
            User.objects.filter(username="baru").delete()
            with _di_tengah(UserCreateForm, lambda: User.objects.create_user("baru")):
                response = self.client.post(url, {**data, "keanggotaan": keanggotaan, "ketua_tim": self.node.pk})
            self.assertContains(response, "Nama pengguna ini sudah dipakai.", msg_prefix=url)
        self.assertEqual(User.objects.filter(username__iexact="baru").count(), 1)

    def test_username_taken_meanwhile_on_daftar(self):
        from accounts.forms import BiodataForm

        self.client.logout()
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media), \
                _di_tengah(BiodataForm, lambda: User.objects.create_user("calon")):
            response = self.client.post(reverse("accounts:daftar_form") + "?matra=darat", {
                "daftar-username": "calon", "daftar-password1": "rahasia-1", "daftar-tipe_identitas": "TNI",
                "daftar-nip": "123", "daftar-nama": "CALON", "daftar-pangkat": "P", "daftar-jabatan": "J",
                "daftar-satuan": self.satuan.pk, "daftar-foto": _jpg(),
            })
        self.assertContains(response, "Nama pengguna ini sudah dipakai.")

    def test_vpn_address_picked_twice_picks_again(self):
        a, b = self._anggota("a", "tim_perbaikan"), self._anggota("b", "tim_perbaikan")
        VpnPeer.objects.create(user=a, peer_name="a")
        terpakai = VpnPeer.objects.get(user=a).client_ip
        asli, panggilan = vpn_utils.ip_bebas, []

        def ip_bebas():
            panggilan.append(1)
            return terpakai if len(panggilan) == 1 else asli()
        with mock.patch.object(vpn_utils, "ip_bebas", ip_bebas):
            response = self.client.post(reverse("accounts:anggota_tim_vpn", args=[b.publik.uuid]), {"peer_name": "b"})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(VpnPeer.objects.get(user=b).client_ip, ("", terpakai))

    def test_vpn_address_typed_twice_is_told(self):
        a, b = self._anggota("a", "tim_perbaikan"), self._anggota("b", "tim_perbaikan")
        ip = f"{list(vpn_utils.subnet().hosts())[7]}/32"
        with _di_tengah(VpnForm, lambda: VpnPeer.objects.create(user=a, peer_name="a", client_ip=ip)):
            response = self.client.post(
                reverse("accounts:anggota_tim_vpn", args=[b.publik.uuid]), {"peer_name": "b", "client_ip": ip},
            )
        self.assertContains(response, "IP ini sudah dipakai peer lain.")
        self.assertFalse(VpnPeer.objects.filter(user=b).exists())

    def test_vehicle_inspected_while_being_deleted(self):
        tim = self._anggota("tim1", "tim_pemeriksaan")
        vehicle = Vehicle.objects.create(nopol="R 1 UJI", merek="MAUNG", group_kendaraan="rantis")
        url = reverse("accounts:laporan_hapus", args=["penambahan", vehicle.uuid])
        self.client.get(url)
        kode = self.client.session[f"hapus_laporan_penambahan_{vehicle.pk}"]
        asli = laporan_hapus._berkas

        def sela(objek):
            PemeriksaanRantis.objects.create(vehicle=vehicle, pemeriksa=tim.lap)
            return asli(objek)
        with mock.patch.object(laporan_hapus, "_berkas", sela):
            response = self.client.post(url, {"captcha": kode}, follow=True)
        self.assertContains(response, "masih punya laporan pemeriksaan")
        self.assertTrue(Vehicle.objects.filter(pk=vehicle.pk).exists())

    def test_a_member_added_while_the_ketua_changes_role_keeps_their_team(self):
        ketua = self._ketua("ketua2")
        node = Anggota.objects.get(user=ketua)
        for baru, lain in (("pimpinan", {}), ("tim_perbaikan", {"ketua_tim": self.node.pk})):
            nama = f"anak-{baru}"
            with _di_tengah(UserEditForm, lambda: self._anggota(nama, "tim_perbaikan", node)):
                response = self.client.post(reverse("accounts:user_edit", args=[ketua.publik.uuid]), {
                    "keanggotaan": baru, "matra": "darat", "satuan": self.satuan.pk, **lain,
                })
            self.assertContains(response, "Ketua Tim ini masih punya anggota.")
            self.assertEqual(Anggota.objects.get(user__username=nama).get_parent().pk, node.pk)
            self.assertEqual(roles.keanggotaan_kode(User.objects.get(pk=ketua.pk)), roles.KETUA_TIM)
            User.objects.filter(username=nama).delete()
            Anggota.objects.filter(pk=node.pk).update(numchild=0)


class BackupGagalTests(_Data, TestCase):
    def setUp(self):
        self._siapkan()
        self.folder = tempfile.mkdtemp()

    def test_a_failed_backup_is_told_and_leaves_nothing(self):
        def gagal(tujuan):
            Path(f"{tujuan}.json").write_text("[")
            raise CommandError("Unable to serialize database")
        with override_settings(BACKUP_DIR=self.folder), mock.patch.object(backup, "_salin_database", gagal):
            response = self.client.post(reverse("accounts:backup_buat"), follow=True)
        self.assertContains(response, "Backup gagal dibuat")
        self.assertEqual(list(Path(self.folder).iterdir()), [])

    def test_a_failed_zip_leaves_nothing(self):
        def salin(tujuan):
            berkas = Path(f"{tujuan}.json")
            berkas.write_text("[]")
            return berkas
        with override_settings(BACKUP_DIR=self.folder), mock.patch.object(backup, "_salin_database", salin), \
                mock.patch.object(backup, "_semua_media", side_effect=OSError("penyimpanan mati")), \
                self.assertRaises(OSError):
            backup.buat("lengkap")
        self.assertEqual(list(Path(self.folder).iterdir()), [])


@unittest.skipUnless(connection.vendor == "postgresql", "SQLite has its own online backup; only PostgreSQL is dumped table by table")
class BackupSambilBekerjaTests(_Data, TransactionTestCase):
    serialized_rollback = True

    def test_a_backup_made_while_someone_saves_can_be_restored(self):
        from django.core.serializers.json import Serializer

        self._siapkan()
        tim = self._anggota("tim1", "tim_tidak_layak")
        vehicle = Vehicle.objects.create(nopol="R 1 UJI", merek="MAUNG", group_kendaraan="rantis")
        asli, sudah = Serializer.end_object, []

        def orang_lain():
            # A biodata after that table was read, and a row pointing at it.
            try:
                biodata = Laporan.objects.create(
                    akun=tim, nip="9", nama="Z", pangkat="P", jabatan="J", satuan=self.satuan, foto="x.jpg",
                )
                KendaraanRusak.objects.create(vehicle=vehicle, pelapor=biodata, alasan="x")
            finally:
                connections.close_all()

        def end_object(serializer, obj):
            if isinstance(obj, Laporan) and not sudah:
                sudah.append(1)
                t = threading.Thread(target=orang_lain)
                t.start()
                t.join()
            return asli(serializer, obj)
        with override_settings(BACKUP_DIR=tempfile.mkdtemp()):
            with mock.patch.object(Serializer, "end_object", end_object):
                berkas = backup.buat("database")
            self.assertEqual(KendaraanRusak.objects.count(), 1)
            backup.pulihkan(berkas)
        self.assertEqual((KendaraanRusak.objects.count(), Laporan.objects.count()), (0, 1))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class FotoTerpotongTests(_Data, TestCase):
    """A photo cut short on its way gets a message on every form, not a 500."""

    def setUp(self):
        self._siapkan()
        self.lap = Laporan.objects.create(
            akun=self.root, nip="1", nama="ROOT", pangkat="P", jabatan="J", satuan=self.satuan, foto="lama.jpg",
        )
        self.vehicle = Vehicle.objects.create(nopol="R 1 UJI", merek="MAUNG", group_kendaraan="rantis")

    def _periksa(self, **foto):
        session = self.client.session
        session["laporan_captcha"] = "ABC234"
        session.save()
        data = {
            "vehicle": str(self.vehicle.uuid), "captcha": "ABC234", "macam_pemeriksaan": "tehnis",
            "kesimpulan": "siap_pakai", "km_berfungsi": "ya", "jam_mesin_berfungsi": "ya",
            "buku_pemeliharaan": "ada", "kondisi_ranmor": "jalan", "km_mil": "10", "jam_mesin": "5",
        }
        for nomor, _ in golongan.GOLONGAN["rantis"].form.alat:
            data[f"alat_{nomor}_kondisi"] = "B"
        return self.client.post(reverse("accounts:pemeriksaan"), {**data, **foto})

    def test_inspection(self):
        nomor = golongan.GOLONGAN["rantis"].form.alat[0][0]
        for nama, pesan in ((f"alat_{nomor}_foto", "bukan gambar yang valid"), ("foto_km", "tidak bisa dibaca")):
            self.assertContains(self._periksa(**{nama: _jpg(terpotong=True)}), pesan, msg_prefix=nama)
            self.assertFalse(PemeriksaanRantis.objects.exists(), nama)
        response = self._periksa(**{f"alat_{nomor}_foto": _jpg(), "foto_km": _jpg()})
        self.assertEqual(response.status_code, 302)
        hasil = PemeriksaanRantis.objects.get()
        item = PemeriksaanRantisItem.objects.get(pemeriksaan=hasil, nomor=nomor)
        self.assertTrue(default_storage.exists(hasil.foto_km.name))
        self.assertTrue(default_storage.exists(item.foto.name))

    def test_every_group_checks_the_odometer_photo(self):
        for kode, cfg in golongan.GOLONGAN.items():
            if "foto_km" in cfg.form.base_fields:
                form = cfg.form({}, MultiValueDict({"foto_km": [_jpg(terpotong=True)]}))
                self.assertIn("tidak bisa dibaca", str(form.errors.get("foto_km")), kode)

    def test_repair(self):
        hasil = PemeriksaanRantis.objects.create(vehicle=self.vehicle, pemeriksa=self.lap)
        item = PemeriksaanRantisItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Aki", kondisi="RB")
        awal = f"perbaikan_{item.pk}_"

        def kirim(foto):
            return self.client.post(reverse("accounts:perbaikan"), {
                "vehicle": str(self.vehicle.uuid), awal + "aktif": "1", awal + "kondisi": "B", awal + "foto": foto,
            })
        self.assertContains(kirim(_jpg(terpotong=True)), "bukan gambar yang valid")
        self.assertFalse(PerbaikanRantis.objects.exists())
        self.assertEqual(kirim(_jpg()).status_code, 302)
        self.assertTrue(default_storage.exists(PerbaikanRantis.objects.get().foto.name))

    def test_rusak(self):
        def kirim(foto):
            return self.client.post(reverse("accounts:rusak"), {
                "vehicle": str(self.vehicle.uuid), "alasan": "Patah", "rusak_foto": foto,
            })
        self.assertContains(kirim(_jpg(terpotong=True)), "bukan gambar yang valid")
        self.assertFalse(KendaraanRusak.objects.exists())
        self.assertEqual(kirim(_jpg()).status_code, 302)
        self.assertTrue(default_storage.exists(KendaraanRusak.objects.get().foto.name))

    def test_info_profil(self):
        def kirim(**foto):
            response = self.client.post(reverse("accounts:info_profile_edit"), {
                "tipe_identitas": "TNI", "nip": "1", "nama": "BARU", "pangkat": "P", "jabatan": "J",
                "satuan": self.satuan.pk, **foto,
            })
            self.lap.refresh_from_db()
            return response
        self.assertContains(kirim(foto=_jpg(terpotong=True)), "tidak bisa dibaca")
        self.assertEqual((self.lap.nama, self.lap.foto.name), ("ROOT", "lama.jpg"))
        # No photo picked: the stored one stays.
        self.assertEqual(kirim().status_code, 204)
        self.assertEqual((self.lap.nama, self.lap.foto.name), ("BARU", "lama.jpg"))
        self.assertEqual(kirim(foto=_jpg()).status_code, 204)
        self.assertTrue(default_storage.exists(self.lap.foto.name))

    def test_daftar(self):
        self.client.logout()

        def kirim(foto):
            return self.client.post(reverse("accounts:daftar_form") + "?matra=darat", {
                "daftar-username": "calon", "daftar-password1": "rahasia-1", "daftar-tipe_identitas": "TNI",
                "daftar-nip": "123", "daftar-nama": "CALON", "daftar-pangkat": "P", "daftar-jabatan": "J",
                "daftar-satuan": self.satuan.pk, "daftar-foto": foto,
            })
        self.assertContains(kirim(_jpg(terpotong=True)), "tidak bisa dibaca")
        self.assertFalse(User.objects.filter(username="calon").exists())
        kirim(_jpg())
        self.assertTrue(default_storage.exists(Laporan.objects.get(akun__username="calon").foto.name))

    def test_non_kendaraan(self):
        def kirim(url, **foto):
            return self.client.post(url, {"nama_barang": "Tenda", "merek": "M", "no_seri": "1", **foto})
        tambah = reverse("accounts:non_kendaraan_create") + "?group=tenda"
        self.assertContains(kirim(tambah, foto=_jpg(terpotong=True)), "tidak bisa dibaca")
        self.assertFalse(NonKendaraan.objects.exists())
        self.assertEqual(kirim(tambah, foto=_jpg()).status_code, 302)
        barang = NonKendaraan.objects.get()
        self.assertTrue(default_storage.exists(barang.foto.name))
        # Edited without picking a photo: the stored one stays.
        kirim(reverse("accounts:non_kendaraan_update", args=[barang.uuid]))
        self.assertEqual(NonKendaraan.objects.get().foto.name, barang.foto.name)


class DashboardTests(_Data, TestCase):
    def test_nothing_is_counted_twice(self):
        self._siapkan()
        for nama in ("dashboard", "dashboard_partial"):
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self.client.get(reverse(f"accounts:{nama}")).status_code, 200)
            sql = [q["sql"] for q in ctx.captured_queries if "COUNT(" in q["sql"] and "dibuat_pada" in q["sql"]]
            # The 30 days start at "now": a moment later in each query.
            sql = [re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d:[\d.]+", "T", q) for q in sql]
            self.assertTrue(sql, nama)
            self.assertEqual(len(sql), len(set(sql)), nama)


class BiodataTests(_Data, TestCase):
    def setUp(self):
        self._siapkan()
        self.tim = self._anggota("tim1", "tim_pemeriksaan")
        self.vehicle = Vehicle.objects.create(nopol="R 1 UJI", merek="MAUNG", group_kendaraan="rantis")

    def _hapus(self, lap):
        return self.client.post(reverse("admin:accounts_laporan_delete", args=[lap.pk]), {"post": "yes"})

    def test_deleting_biodata_never_takes_work_along(self):
        hasil = PemeriksaanRantis.objects.create(vehicle=self.vehicle, pemeriksa=self.tim.lap)
        item = PemeriksaanRantisItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Aki", kondisi="RB")
        perbaikan = self._anggota("tim2", "tim_perbaikan").lap
        PerbaikanRantis.objects.create(teknisi=perbaikan, item=item, kondisi="B")
        rusak = self._anggota("tim3", "tim_tidak_layak").lap
        KendaraanRusak.objects.create(vehicle=self.vehicle, pelapor=rusak, alasan="x")
        for lap in (self.tim.lap, perbaikan, rusak):
            self._hapus(lap)
            self.assertTrue(Laporan.objects.filter(pk=lap.pk).exists(), lap)
        self.assertEqual(
            [m.objects.count() for m in (PemeriksaanRantis, PerbaikanRantis, KendaraanRusak)], [1, 1, 1],
        )

    def test_no_table_is_deleted_along_with_biodata(self):
        self.assertEqual([r.related_model.__name__ for r in Laporan._meta.related_objects if r.on_delete is CASCADE], [])

    def test_biodata_without_work_can_be_deleted(self):
        self.assertEqual(self._hapus(self.tim.lap).status_code, 302)
        self.assertFalse(Laporan.objects.filter(pk=self.tim.lap.pk).exists())

    def test_the_newest_of_two_biodata_is_shown(self):
        # The newest has the lower pk: reading them unordered ends on the other.
        Laporan.objects.filter(pk=self.tim.lap.pk).update(nama="NAMA BARU", nip="999")
        lama = Laporan.objects.create(
            akun=self.tim, nip="111", nama="NAMA LAMA", pangkat="P", jabatan="J", satuan=self.satuan, foto="x.jpg",
        )
        Laporan.objects.filter(pk=lama.pk).update(dibuat_pada="2020-01-01T00:00Z")
        for url in (reverse("accounts:anggota_tim"), reverse("accounts:laporan_tim_detail", args=[self.node.uuid])):
            response = self.client.get(url)
            self.assertContains(response, "NAMA BARU", msg_prefix=url)
            self.assertNotContains(response, "NAMA LAMA", msg_prefix=url)


class TanpaPeranTests(_Data, TestCase):
    """An account without a role (made in /admin/) opens only its own profile."""

    def setUp(self):
        self.user = User.objects.create_user("kosong", password="x")
        self.client.force_login(self.user)

    def test_every_menu_is_closed(self):
        self.assertEqual(roles.allowed_menus(self.user), {"info_profile"})
        for nama in ("dashboard", "pengaturan", "user_create", "laporan_pemeriksaan", "pemeriksaan", "history"):
            self.assertRedirects(self.client.get(reverse(f"accounts:{nama}")), reverse("accounts:info_profile"), msg_prefix=nama)

    def test_nobody_can_be_added(self):
        self.client.post(reverse("accounts:user_create"), {"username": "baru", "keanggotaan": "ketua_tim", "matra": "darat"})
        self.assertFalse(User.objects.filter(username="baru").exists())


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class BatasTimTests(_Data, TestCase):
    """What a Ketua Tim opens and deletes stops at their own team."""

    def setUp(self):
        self._siapkan()
        self.ketua2 = self._ketua("ketua2")
        node2 = Anggota.objects.get(user=self.ketua2)
        self.pemeriksa = self._anggota("tim1", "tim_pemeriksaan")
        self.sendiri = self._anggota("tim1b", "tim_perbaikan")
        self.lain = self._anggota("tim2", "tim_perbaikan", node2)
        self.vehicle = Vehicle.objects.create(
            nopol="R 1 UJI", merek="MAUNG", group_kendaraan="rantis", ditambahkan_oleh=self.pemeriksa,
        )
        self.hasil = PemeriksaanRantis.objects.create(vehicle=self.vehicle, pemeriksa=self.pemeriksa.lap)
        self.item = PemeriksaanRantisItem.objects.create(
            pemeriksaan=self.hasil, nomor=1, nama_alat="Aki", kondisi="RB",
        )
        self.client.force_login(self.ketua)

    def _perbaikan(self, user):
        return PerbaikanRantis.objects.create(teknisi=user.lap, item=self.item, kondisi="B")

    def _hapus(self, jenis, sela=None):
        """The dialog, then (after ``sela()``) the deletion with its code."""
        url = reverse("accounts:laporan_hapus", args=[jenis, self.vehicle.uuid])
        dialog = self.client.get(url)
        if sela:
            sela()
        self.client.post(url, {"captcha": self.client.session.get(f"hapus_laporan_{jenis}_{self.vehicle.pk}", "")})
        return dialog

    def test_pdfs_of_another_team_are_refused(self):
        milik = self._perbaikan(self.sendiri)
        for nama, args in (
            ("laporan_pemeriksaan_pdf", ["rantis", self.hasil.uuid]),
            ("laporan_perbaikan_pdf", ["rantis", milik.uuid]),
            ("laporan_penambahan_pdf", [self.vehicle.uuid]),
        ):
            url = reverse(f"accounts:{nama}", args=args)
            for user, status in ((self.ketua, 200), (self.ketua2, 404), (self.root, 200)):
                self.client.force_login(user)
                self.assertEqual(self.client.get(url).status_code, status, (nama, user.username))

    def test_an_inspection_another_team_repaired_is_kept(self):
        self._perbaikan(self.lain)
        self.assertContains(self._hapus("pemeriksaan"), "tim lain")
        self.assertEqual((PemeriksaanRantis.objects.count(), PerbaikanRantis.objects.count()), (1, 1))

    def test_a_repair_by_another_team_saved_meanwhile_is_kept(self):
        self._hapus("pemeriksaan", sela=lambda: self._perbaikan(self.lain))
        self.assertEqual((PemeriksaanRantis.objects.count(), PerbaikanRantis.objects.count()), (1, 1))

    def test_work_of_an_account_since_deleted_counts_as_another_teams(self):
        self._perbaikan(self.lain)
        self.lain.delete()
        self._hapus("pemeriksaan")
        self.assertEqual(PerbaikanRantis.objects.count(), 1)

    def test_the_teams_own_inspection_and_repair_are_deleted(self):
        self._perbaikan(self.sendiri)
        self._hapus("pemeriksaan")
        self.assertEqual((PemeriksaanRantis.objects.count(), PerbaikanRantis.objects.count()), (0, 0))

    def test_a_vehicle_another_team_declared_rusak_is_kept(self):
        self.hasil.delete()
        rusak = KendaraanRusak.objects.create(vehicle=self.vehicle, pelapor=self.lain.lap, alasan="x")
        self.assertContains(self._hapus("penambahan"), "tim lain")
        self.assertTrue(Vehicle.objects.filter(pk=self.vehicle.pk).exists())
        self.assertTrue(KendaraanRusak.objects.filter(pk=rusak.pk).exists())
        KendaraanRusak.objects.filter(pk=rusak.pk).update(pelapor=self.sendiri.lap)
        self._hapus("penambahan")
        self.assertFalse(Vehicle.objects.filter(pk=self.vehicle.pk).exists())

    def test_an_admin_and_a_superuser_can_go_on(self):
        admin = User.objects.create_user("admin1", password="x")
        admin.groups.add(Group.objects.get(name=roles.GROUP_NAMES[roles.ADMIN_ROLE]))
        AkunPublik.objects.filter(user=admin).update(matra="darat")
        for user in (admin, self.root):
            hasil = PemeriksaanRantis.objects.create(vehicle=self.vehicle, pemeriksa=self.pemeriksa.lap)
            item = PemeriksaanRantisItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Aki", kondisi="RB")
            PerbaikanRantis.objects.create(teknisi=self.lain.lap, item=item, kondisi="B")
            self.client.force_login(user)
            self._hapus("pemeriksaan")
            self.assertEqual(PemeriksaanRantis.objects.count(), 0, user.username)


class LoginApiTests(TransactionTestCase):
    IP = "203.0.113.7"

    def setUp(self):
        User.objects.create_user("teknisi1", password="rahasia-123")

    def _login(self, client, sandi, ip=IP):
        header = {"X-Real-IP": ip} if ip else {}
        return client.post("/auth/login", json={"username": "teknisi1", "password": sandi}, headers=header)

    def test_guessing_locks_the_username_as_on_the_web(self):
        with TestClient(api) as client:
            for _ in range(batas_login.BATAS_USERNAME):
                self.assertEqual(self._login(client, "salah").status_code, 401)
            self.assertEqual(self._login(client, "rahasia-123").status_code, 429)
        self.assertEqual(
            AktivitasMencurigakan.objects.filter(jenis="login_gagal", ip=self.IP).count(), batas_login.BATAS_USERNAME,
        )
        # The same lock holds on the web page.
        response = self.client.post(reverse("accounts:login"), {"username": "teknisi1", "password": "rahasia-123"})
        self.assertContains(response, "Terlalu banyak percobaan login")

    def test_a_success_clears_the_count(self):
        with TestClient(api) as client:
            self._login(client, "salah")
            self.assertEqual(self._login(client, "rahasia-123").status_code, 200)
        self.assertFalse(GagalLogin.objects.filter(kunci="u:teknisi1").exists())

    def test_without_a_known_address_only_the_username_counts(self):
        with TestClient(api) as client:
            self._login(client, "salah", ip=None)
        self.assertEqual(list(GagalLogin.objects.values_list("kunci", flat=True)), ["u:teknisi1"])
