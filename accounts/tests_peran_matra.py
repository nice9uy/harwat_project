"""Roles and matra: who manages a Pimpinan Ketua Tim, a team's one matra,
unfinished work on a role change, and an Admin's place in the tree."""
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts import dashboard, roles
from accounts.models import AkunPublik, Anggota, BawahanPimpinan, DraftPemeriksaan, PekerjaanAktif, VpnPeer
from accounts.tests_bantu import akun
from fleet.models import Vehicle


def _akun(username, kode, matra=""):
    user = akun(username, kode)
    AkunPublik.objects.filter(user=user).update(matra=matra)
    return User.objects.get(pk=user.pk)


class _DuaMatra(TestCase):
    """An Admin of Darat and one of Laut, each with a Ketua Tim; a member in the Darat team."""

    def setUp(self):
        self.root = akun("root", "superuser")
        self.admin, self.admin_laut = _akun("adm_darat", "admin", "darat"), _akun("adm_laut", "admin", "laut")
        self.ketua, self.ketua_laut = _akun("k_darat", "ketua_tim", "darat"), _akun("k_laut", "ketua_tim", "laut")
        self.node = Anggota.add_root(user=self.ketua, admin=self.admin)
        self.node_laut = Anggota.add_root(user=self.ketua_laut, admin=self.admin_laut)
        self.tim = _akun("tim1", "tim_pemeriksaan", "darat")
        Anggota.objects.get(pk=self.node.pk).add_child(user=self.tim)

    def _url(self, nama, user):
        return reverse(f"accounts:{nama}", args=[user.publik.uuid])

    def _edit(self, user, **data):
        return self.client.post(self._url("user_edit", user), data)

    def _matra(self, user):
        return AkunPublik.objects.get(user=user).matra

    def _peran(self, user):
        return roles.keanggotaan_kode(User.objects.get(pk=user.pk))


class PimpinanKetuaTimHanyaSuperuserTests(_DuaMatra):
    """A Pimpinan Ketua Tim sees any team picked for them: an Admin making or
    taking over one would see other Admins' teams."""

    def setUp(self):
        super().setUp()
        self.pimpinan = _akun("pim", "pimpinan_tim", "laut")
        BawahanPimpinan.objects.create(pimpinan=self.pimpinan, ketua=self.node_laut)
        self.client.force_login(self.admin)

    def test_an_admin_makes_none(self):
        tambah = reverse("accounts:user_create")
        self.assertNotContains(self.client.get(tambah), 'value="pimpinan_tim"')
        self.client.post(tambah, {
            "username": "mata2", "keanggotaan": "pimpinan_tim", "matra": "darat", "bawahan": [self.node_laut.pk],
        })
        self.assertFalse(User.objects.filter(username="mata2").exists())

    def test_an_admin_does_not_turn_their_own_ketua_into_one(self):
        kosong = _akun("k_kosong", "ketua_tim", "darat")
        Anggota.add_root(user=kosong, admin=self.admin)
        self._edit(kosong, keanggotaan="pimpinan_tim", matra="darat", bawahan=[self.node_laut.pk])
        self.assertEqual(self._peran(kosong), "ketua_tim")

    def test_an_admin_does_not_touch_one(self):
        self.client.post(self._url("user_reset_password", self.pimpinan))
        self.assertFalse(User.objects.get(pk=self.pimpinan.pk).check_password(roles.DEFAULT_PASSWORD))
        self._edit(self.pimpinan, keanggotaan="pimpinan_tim", matra="darat", bawahan=[self.node.pk])
        self.assertEqual(BawahanPimpinan.objects.get(pimpinan=self.pimpinan).ketua, self.node_laut)
        self.client.get(self._url("user_delete", self.pimpinan))
        self.assertNotIn(f"delete_captcha_{self.pimpinan.pk}", self.client.session)

    def test_a_superuser_still_does(self):
        self.client.force_login(self.root)
        self._edit(self.pimpinan, keanggotaan="pimpinan_tim", matra="darat", bawahan=[self.node.pk])
        self.assertEqual(BawahanPimpinan.objects.get(pimpinan=self.pimpinan).ketua, self.node)


class MatraTimTests(_DuaMatra):
    """A Tim member's matra is their Ketua Tim's."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.root)

    def test_the_team_follows_the_ketua(self):
        self._edit(self.ketua, keanggotaan="ketua_tim", matra="laut")
        self.assertEqual((self._matra(self.ketua), self._matra(self.tim)), ("laut", "laut"))
        ketua = User.objects.get(pk=self.ketua.pk)
        self.assertIn(self.tim.pk, dashboard.cakupan_matra(ketua, "laut"))

    def test_a_member_has_no_matra_of_their_own(self):
        self._edit(self.tim, keanggotaan="tim_pemeriksaan", ketua_tim=self.node.pk, matra="udara")
        self.assertEqual(self._matra(self.tim), "darat")

    def test_a_member_moved_takes_the_new_team_s(self):
        self._edit(self.tim, keanggotaan="tim_pemeriksaan", ketua_tim=self.node_laut.pk, matra="darat")
        self.assertEqual(Anggota.objects.get(user=self.tim).get_parent(), self.node_laut)
        self.assertEqual(self._matra(self.tim), "laut")

    def test_a_ketua_without_one_passes_on_their_admin_s(self):
        AkunPublik.objects.filter(user=self.ketua).update(matra="")
        self._edit(self.tim, keanggotaan="tim_pemeriksaan", ketua_tim=self.node.pk, matra="udara")
        self.assertEqual(self._matra(self.tim), "darat")
        self._edit(self.admin, keanggotaan="admin", matra="udara")
        self.assertEqual(self._matra(self.tim), "udara")
        # Another Admin's team, and a Ketua Tim with their own, stay as they are.
        self.assertEqual(self._matra(self.ketua_laut), "laut")

    def test_a_member_keeps_theirs_when_nobody_above_has_one(self):
        AkunPublik.objects.filter(user__in=[self.ketua, self.admin]).update(matra="")
        self._edit(self.tim, keanggotaan="tim_pemeriksaan", ketua_tim=self.node.pk, matra="udara")
        self.assertEqual(self._matra(self.tim), "udara")
        kosong = self._edit(self.tim, keanggotaan="tim_pemeriksaan", ketua_tim=self.node.pk, matra="")
        self.assertContains(kosong, "Pilih matra untuk user ini.")

    def test_the_command_brings_old_data_into_line(self):
        AkunPublik.objects.filter(user=self.tim).update(matra="udara")
        keluar = StringIO()
        call_command("samakan_satuan_tim", stdout=keluar)
        self.assertIn("tim1: Matra Udara -> Matra Darat (Ketua Tim k_darat)", keluar.getvalue())
        self.assertEqual(self._matra(self.tim), "udara")  # only shown
        call_command("samakan_satuan_tim", "--terapkan", stdout=StringIO())
        self.assertEqual(self._matra(self.tim), "darat")
        keluar = StringIO()
        call_command("samakan_satuan_tim", stdout=keluar)
        self.assertNotIn("tim1", keluar.getvalue())


class GantiPeranPekerjaanTests(_DuaMatra):
    """Work under way belongs to the role: the role isn't changed until it is
    saved or cancelled, or it could never be."""

    def setUp(self):
        super().setUp()
        self.vehicle = Vehicle.objects.create(nopol="B 7 GP", merek="Uji")
        self.client.force_login(self.root)

    def test_edit_refuses_while_an_inspection_is_unfinished(self):
        DraftPemeriksaan.objects.create(vehicle=self.vehicle, pemeriksa=self.tim, data={})
        for data in ({"keanggotaan": "tim_perbaikan", "ketua_tim": self.node.pk}, {"keanggotaan": "ketua_tim"}):
            response = self._edit(self.tim, matra="darat", **data)
            self.assertContains(response, "Pemeriksaan B 7 GP")
            self.assertEqual(self._peran(self.tim), "tim_pemeriksaan")
        # The rest of the account can be edited, and the role once it is cancelled.
        self._edit(self.tim, keanggotaan="tim_pemeriksaan", ketua_tim=self.node_laut.pk, matra="laut")
        self.assertEqual(Anggota.objects.get(user=self.tim).get_parent(), self.node_laut)
        DraftPemeriksaan.objects.all().delete()
        self._edit(self.tim, keanggotaan="tim_perbaikan", ketua_tim=self.node.pk, matra="darat")
        self.assertEqual(self._peran(self.tim), "tim_perbaikan")

    def test_ubah_tim_refuses_while_a_repair_is_under_way(self):
        teknisi = _akun("tek", "tim_perbaikan", "darat")
        Anggota.objects.get(pk=self.node.pk).add_child(user=teknisi)
        PekerjaanAktif.objects.create(user=teknisi, jenis="perbaikan", vehicle=self.vehicle)
        self.client.force_login(self.ketua)
        response = self.client.post(self._url("anggota_tim_ubah", teknisi), {"keanggotaan": "tim_pemeriksaan"})
        self.assertContains(response, "Tim tidak bisa diubah")
        self.assertContains(response, "Perbaikan B 7 GP")
        self.assertEqual(self._peran(teknisi), "tim_perbaikan")

    def test_an_addition_has_no_vehicle_to_name(self):
        penambah = _akun("pen", "tim_penambahan_data", "darat")
        Anggota.objects.get(pk=self.node.pk).add_child(user=penambah)
        PekerjaanAktif.objects.create(user=penambah, jenis="penambahan", keterangan="Motor")
        self.assertContains(self.client.get(self._url("anggota_tim_ubah", penambah)), "Penambahan Data Motor")
        response = self._edit(penambah, keanggotaan="ketua_tim", matra="darat")
        self.assertContains(response, "Penambahan Data Motor")

    def test_leftovers_of_someone_no_longer_in_a_tim_do_not_lock_them(self):
        # They have no Status menu to cancel it with.
        kosong = _akun("k_kosong", "ketua_tim", "darat")
        Anggota.add_root(user=kosong)
        DraftPemeriksaan.objects.create(vehicle=self.vehicle, pemeriksa=kosong, data={})
        self._edit(kosong, keanggotaan="tim_pemeriksaan", ketua_tim=self.node.pk, matra="darat")
        self.assertEqual(self._peran(kosong), "tim_pemeriksaan")


class VpnLewatEditTests(_DuaMatra):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.root)

    def _simpan(self, nama):
        self._edit(self.ketua, keanggotaan="ketua_tim", matra="darat", vpn_peer_name=nama)
        return VpnPeer.objects.get(user=self.ketua)

    def test_a_peer_made_in_edit_has_its_keys(self):
        from accounts.vpn_utils import server_conf
        peer = self._simpan("pc1")
        self.assertTrue(peer.private_key and peer.public_key)
        self.assertIn(peer.public_key, server_conf())
        # Renaming it keeps them: the phone's config stays valid.
        lagi = self._simpan("pc2")
        self.assertEqual((lagi.peer_name, lagi.private_key, lagi.client_ip), ("pc2", peer.private_key, peer.client_ip))

    def test_a_peer_left_without_keys_gets_them(self):
        VpnPeer.objects.create(user=self.ketua, peer_name="pc1")
        self.assertTrue(self._simpan("pc1").private_key)


class HapusAdminTests(_DuaMatra):
    def test_hapus_vpn_of_an_admin_with_ketua_is_refused(self):
        VpnPeer.objects.create(user=self.admin, peer_name="a")
        self.client.force_login(self.root)
        url = self._url("anggota_tim_vpn_hapus", self.admin)
        self.assertContains(self.client.get(url), "masih punya Ketua Tim")
        self.client.post(url, {"captcha": ""})
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())

    def test_a_ketua_added_while_the_admin_is_deleted_is_no_error(self):
        from accounts.views import _hapus_akun
        self.assertFalse(_hapus_akun(self.admin, None))
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())


class AdminTanpaMatraTests(_DuaMatra):
    """An Admin not given a matra yet sees their own teams, not everyone's."""

    def test_reports_and_dashboard_hold_their_own_teams(self):
        AkunPublik.objects.filter(user=self.admin).update(matra="")
        Vehicle.objects.create(nopol="B 1 DR", merek="Uji", group_kendaraan="B", ditambahkan_oleh=self.tim)
        Vehicle.objects.create(nopol="B 2 LT", merek="Uji", group_kendaraan="B", ditambahkan_oleh=self.ketua_laut)
        admin = User.objects.get(pk=self.admin.pk)
        self.assertEqual(dashboard.cakupan_laporan(admin), {self.admin.pk, self.ketua.pk, self.tim.pk})
        self.client.force_login(admin)
        dasbor = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(dasbor.context["fleet_summary_kendaraan"]["total"], 1)
