"""A Tim member's Satuan follows their Ketua Tim's, and so does the work they
are credited with in the reports and the dashboard."""
from io import StringIO
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.forms import simpan_satuan, terapkan_keanggotaan
from accounts.models import AkunPublik, Anggota, Laporan, Satuan
from accounts.satuan_io import impor_baris
from accounts.tests_bantu import akun, kode_hapus
from fleet.models import Vehicle


def _akun(username, grup):
    user = User.objects.create_user(username=username, password="rahasia-123")
    user.groups.add(Group.objects.get(name=grup))
    return user


class SatuanTimTests(TestCase):
    def setUp(self):
        self.a, self.b = Satuan.objects.create(nama="Satuan A"), Satuan.objects.create(nama="Satuan B")
        self.ketua = _akun("ketua_a", "Ketua Tim")
        self.node = Anggota.add_root(user=self.ketua)
        simpan_satuan(self.ketua, self.a)
        self.tim = _akun("tim_b", "Tim Penambahan Data")
        Anggota.objects.get(pk=self.node.pk).add_child(user=self.tim)

    def _biodata(self, user, satuan):
        return Laporan.objects.create(akun=user, nip=user.username, nama=user.username.upper(), pangkat="P", jabatan="J", satuan=satuan, foto="x.jpg")

    def test_a_member_s_biodata_and_account_take_the_ketua_s_unit(self):
        biodata = self._biodata(self.tim, self.b)
        biodata.refresh_from_db()
        self.assertEqual(biodata.satuan, self.a)
        simpan_satuan(self.tim, self.b)
        self.assertEqual(AkunPublik.objects.get(user=self.tim).satuan, self.a)

    def test_vehicles_a_member_adds_count_for_the_ketua_s_unit(self):
        Vehicle.objects.create(nopol="B 1 ZZ", merek="Uji", group_kendaraan="B", ditambahkan_oleh=self.tim, penambah=self._biodata(self.tim, self.b))
        self.assertEqual(list(Vehicle.objects.values_list("penambah__satuan__nama", flat=True)), ["Satuan A"])

    def test_the_team_follows_a_change_of_the_ketua_s_unit_and_a_move(self):
        self._biodata(self.tim, self.b)
        simpan_satuan(self.ketua, self.b)
        self.assertEqual(Laporan.objects.get(akun=self.tim).satuan, self.b)
        ketua_c = _akun("ketua_c", "Ketua Tim")
        node_c = Anggota.add_root(user=ketua_c)
        simpan_satuan(ketua_c, self.a)
        terapkan_keanggotaan(self.tim, "tim_penambahan_data", node_c)
        self.assertEqual(Laporan.objects.get(akun=self.tim).satuan, self.a)

    def test_info_profile_shows_the_unit_locked(self):
        self._biodata(self.tim, self.a)
        self.client.login(username="tim_b", password="rahasia-123")
        form = self.client.get(reverse("accounts:info_profile_edit"), HTTP_HX_REQUEST="true")
        self.assertContains(form, "Mengikuti satuan Ketua Tim Anda.")
        self.assertContains(form, "Satuan A")

    def test_command_for_older_data(self):
        lama = self._biodata(self.tim, self.a)
        Laporan.objects.filter(pk=lama.pk).update(satuan=self.b)  # as before the rule
        keluar = StringIO()
        call_command("samakan_satuan_tim", stdout=keluar)
        self.assertIn("tim_b: Satuan A, Satuan B -> Satuan A", keluar.getvalue())
        self.assertEqual(Laporan.objects.get(pk=lama.pk).satuan, self.b)  # only shown
        call_command("samakan_satuan_tim", "--terapkan", stdout=StringIO())
        self.assertEqual(Laporan.objects.get(pk=lama.pk).satuan, self.a)

    def _satuan(self, user):
        """(the account's unit, the units on their biodata)"""
        return (
            AkunPublik.objects.get(user=user).satuan,
            list(Laporan.objects.filter(akun=user).values_list("satuan__nama", flat=True)),
        )

    def _simpan_profil(self, **data):
        self.client.force_login(self.ketua)
        response = self.client.post(reverse("accounts:info_profile_edit"), {
            "tipe_identitas": "TNI", "nip": "1", "nama": "K", "pangkat": "P", "jabatan": "J", **data,
        })
        self.assertEqual(response.status_code, 204)

    def test_a_ketua_changing_it_in_info_profil_takes_the_team_along(self):
        self._biodata(self.ketua, self.a)
        self._biodata(self.tim, self.a)
        self._simpan_profil(satuan=self.b.pk)
        for user in (self.ketua, self.tim):
            self.assertEqual(self._satuan(user), (self.b, ["Satuan B"]), user)

    def test_changing_the_ketua_s_account_changes_their_biodata(self):
        self._biodata(self.ketua, self.a)
        self.client.force_login(akun("root", "superuser"))
        self.client.post(reverse("accounts:user_edit", args=[self.ketua.publik.uuid]), {
            "keanggotaan": "ketua_tim", "matra": "darat", "satuan": self.b.pk,
        })
        self.assertEqual(self._satuan(self.ketua), (self.b, ["Satuan B"]))

    def test_info_profil_starts_on_the_unit_in_use(self):
        """Data from before the two were kept the same: saving another field
        must not bring the biodata's old unit back."""
        lama = self._biodata(self.ketua, self.a)
        Laporan.objects.filter(pk=lama.pk).update(satuan=self.b)
        self.client.force_login(self.ketua)
        form = self.client.get(reverse("accounts:info_profile_edit"), HTTP_HX_REQUEST="true").context["form"]
        self.assertEqual(form["satuan"].value(), self.a.pk)

    def test_saving_an_older_biodata_changes_nothing(self):
        lama = self._biodata(self.ketua, self.a)
        self._biodata(self.ketua, self.a)
        lama.satuan = self.b
        lama.save()
        self.assertEqual(self._satuan(self.ketua), (self.a, ["Satuan A", "Satuan A"]))

    def test_command_covers_the_ketua_s_own_biodata(self):
        lama = self._biodata(self.ketua, self.a)
        Laporan.objects.filter(pk=lama.pk).update(satuan=self.b)
        keluar = StringIO()
        call_command("samakan_satuan_tim", stdout=keluar)
        self.assertIn("ketua_a: Satuan A, Satuan B -> Satuan A", keluar.getvalue())
        call_command("samakan_satuan_tim", "--terapkan", stdout=StringIO())
        self.assertEqual(self._satuan(self.ketua), (self.a, ["Satuan A"]))


class SatuanHapusTests(TestCase):
    def setUp(self):
        self.satuan = Satuan.objects.create(nama="YON UJI")
        self.root = akun("root", "superuser")
        self.client.force_login(self.root)

    def _hapus(self):
        return self.client.post(
            reverse("accounts:satuan_delete", args=[self.satuan.uuid]),
            kode_hapus(self.client, f"satuan:{self.satuan.uuid}"), follow=True,
        )

    def test_a_unit_an_account_has_is_kept(self):
        AkunPublik.objects.filter(user=self.root).update(satuan=self.satuan)
        self.assertContains(self._hapus(), "masih dipakai di akun")
        self.assertEqual(AkunPublik.objects.get(user=self.root).satuan, self.satuan)

    def test_a_unit_picked_while_it_is_being_deleted_is_kept(self):
        asli = Satuan.delete

        def delete(satuan):
            Laporan.objects.create(nip="1", nama="A", pangkat="P", jabatan="J", satuan=satuan, foto="x.jpg")
            return asli(satuan)
        with mock.patch.object(Satuan, "delete", delete):
            self.assertContains(self._hapus(), "masih dipakai")
        self.assertTrue(Satuan.objects.filter(pk=self.satuan.pk).exists())

    def test_an_unused_unit_is_deleted(self):
        self.assertContains(self._hapus(), "berhasil dihapus")
        self.assertFalse(Satuan.objects.exists())


class SatuanKembarTests(TestCase):
    """Names that differ only in capitals or spaces are the same unit."""

    def setUp(self):
        self.satuan = Satuan.objects.create(nama="YON BARU")
        self.client.force_login(akun("root", "superuser"))

    def _simpan(self, nama, satuan=None, **data):
        url = reverse("accounts:satuan_update", args=[satuan.uuid]) if satuan else reverse("accounts:satuan_create")
        return self.client.post(url, {"nama": nama, "matra": "darat", **data})

    def _nama(self):
        return sorted(Satuan.objects.values_list("nama", flat=True))

    def test_a_twin_is_refused(self):
        for nama in ("yon baru", "YON  BARU", " Yon   Baru "):
            self.assertContains(self._simpan(nama), "Satuan YON BARU sudah ada.", msg_prefix=nama)
        self.assertEqual(self._nama(), ["YON BARU"])

    def test_spaces_are_tidied_and_a_unit_can_change_its_own_capitals(self):
        self._simpan("YON   LAIN")
        self._simpan("Yon Baru", self.satuan)
        self.assertEqual(self._nama(), ["YON LAIN", "Yon Baru"])

    def test_a_twin_from_before_can_still_be_edited(self):
        lama = Satuan.objects.create(nama="yon baru")
        self._simpan("yon baru", lama, keterangan="catatan")
        lama.refresh_from_db()
        self.assertEqual(lama.keterangan, "catatan")

    def test_import_takes_them_as_the_same_unit(self):
        hasil = impor_baris([["Nama Satuan", "Keterangan"], ["yon  baru", "catatan"], ["Yon Lain", ""], ["YON LAIN", ""]])
        self.assertEqual(self._nama(), ["YON BARU", "Yon Lain"])
        self.assertEqual(hasil, {"baru": 1, "diperbarui": 1, "sama": 0, "dilewati": 1})
        self.satuan.refresh_from_db()
        self.assertEqual(self.satuan.keterangan, "catatan")

    def test_import_keeps_older_twins_apart(self):
        lama = Satuan.objects.create(nama="yon baru")
        impor_baris([["Nama Satuan", "Keterangan"], ["YON BARU", "satu"], ["yon baru", "dua"]])
        self.satuan.refresh_from_db()
        lama.refresh_from_db()
        self.assertEqual((self.satuan.keterangan, lama.keterangan), ("satu", "dua"))
