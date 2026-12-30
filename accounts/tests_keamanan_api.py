"""The API follows the web's rules (password change, blacklist, maintenance),
attacks are logged whatever they carry, and no table grows without end."""
import datetime
import time
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django_bolt.auth import create_token_pair
from django_bolt.testing import TestClient

from accounts import bersih, keamanan
from accounts.api import api
from accounts.models import AktivitasMencurigakan as A
from accounts.models import GagalLogin, IpBlokir, Pemeliharaan, RevokedToken, Satuan
from fleet.api import api as api_kendaraan
from fleet.models import Vehicle


class _Api(TransactionTestCase):
    def setUp(self):
        keamanan.segarkan_blokir()
        keamanan.lupakan_pemeliharaan()
        self.addCleanup(keamanan.segarkan_blokir)
        self.addCleanup(keamanan.lupakan_pemeliharaan)
        self.bos = User.objects.create_superuser("bos", password="rahasia-123")
        # Not through /auth/login: all tests of a run share its limit of tries per second.
        self.token = self._sebagai_dict(
            create_token_pair(self.bos, secret=settings.SECRET_KEY, method="pwd", claims=keamanan.klaim_token(self.bos)))

    def _sebagai_dict(self, pasangan):
        return {"access_token": pasangan.access_token, "refresh_token": pasangan.refresh_token}

    def _login(self, username, password):
        """The API's answer to this login, tried again when other tests used up that limit."""
        with TestClient(api) as c:
            for _ in range(10):
                jawaban = c.post("/auth/login", json={"username": username, "password": password})
                if jawaban.status_code != 429:
                    break
                time.sleep(0.5)
        return jawaban

    def _kepala(self, nama="access_token", **lain):
        return {"Authorization": f"Bearer {self.token[nama]}", **lain}

    def _kendaraan(self, **lain):
        with TestClient(api_kendaraan) as c:
            return c.get("/api/vehicles", headers=self._kepala(**lain)).status_code

    def _perpanjang(self):
        with TestClient(api) as c:
            return c.post("/auth/refresh", headers=self._kepala("refresh_token"))


class TokenTests(_Api):
    def test_the_token_of_a_login_opens_the_vehicles(self):
        self.token = self._login("bos", "rahasia-123").json()
        self.assertEqual(self._kendaraan(), 200)
        self.assertEqual(self._perpanjang().status_code, 200)

    def test_a_new_password_ends_every_token(self):
        self.assertEqual(self._kendaraan(), 200)
        self.bos.set_password("sandi-baru-456")
        self.bos.save()
        self.assertEqual(self._kendaraan(), 403)
        self.assertEqual(self._perpanjang().status_code, 401)

    def test_a_renewed_token_goes_on_working(self):
        for _ in range(2):
            jawaban = self._perpanjang()
            self.assertEqual(jawaban.status_code, 200)
            self.token = jawaban.json()
            self.assertEqual(self._kendaraan(), 200)

    def test_a_switched_off_account_renews_nothing(self):
        User.objects.update(is_active=False)
        self.assertEqual(self._perpanjang().status_code, 401)

    def test_one_from_before_this_rule_is_refused(self):
        lama = create_token_pair(self.bos, secret=settings.SECRET_KEY, method="pwd")
        self.token = self._sebagai_dict(lama)
        self.assertEqual(self._kendaraan(), 403)
        self.assertEqual(self._perpanjang().status_code, 401)

    def test_a_username_with_a_nul_is_a_wrong_login(self):
        with mock.patch("accounts.api.aauthenticate", side_effect=AssertionError("PostgreSQL refuses it")):
            self.assertEqual(self._login("a\x00b", "x").status_code, 401)


class PintuApiTests(_Api):
    def test_a_blocked_address_reaches_no_vehicle(self):
        IpBlokir.objects.create(alamat="203.0.113.9")
        keamanan.segarkan_blokir()
        self.assertEqual(self._kendaraan(**{"X-Real-IP": "203.0.113.9"}), 403)
        self.assertEqual(self._kendaraan(**{"X-Real-IP": "203.0.113.10"}), 200)

    def test_nothing_is_changed_during_maintenance(self):
        Pemeliharaan.objects.create(aktif=True)
        keamanan.lupakan_pemeliharaan()
        with TestClient(api_kendaraan) as c:
            jawaban = c.post("/api/vehicles", json={"nopol": "B 1 MT", "merek": "Uji"}, headers=self._kepala())
            self.assertEqual(jawaban.status_code, 503)
            self.assertEqual(c.get("/api/fleet/summary", headers=self._kepala()).status_code, 503)
        self.assertFalse(Vehicle.objects.exists())

    def test_the_api_knows_the_visitor_behind_nginx(self):
        # Its login limit counts per address: without this, nginx's for everyone.
        self.assertEqual(settings.BOLT_TRUSTED_PROXIES, [str(j) for j in keamanan.JARINGAN_PROXY])


class NulTests(TestCase):
    """PostgreSQL stores no NUL character: an attack carrying one ended in a
    500 before it was logged."""

    def setUp(self):
        keamanan.segarkan_blokir()

    def test_the_attack_is_logged_and_refused(self):
        jawaban = self.client.get("/login/?q=%3Csvg%20onload%3D1%00%3E")
        self.assertEqual(jawaban.status_code, 400)
        self.assertNotIn("\x00", A.objects.get().detail)

    def test_encoded_twice_it_is_logged_too(self):
        self.client.get("/login/?q=%3Csvg%20onload%3D1%2500%3E")
        self.assertNotIn("\x00", A.objects.get().detail)

    def test_no_page_searches_for_one(self):
        self.assertEqual(self.client.get("/armada/?q=a%00").status_code, 400)
        self.assertEqual(self.client.get("/a%00/").status_code, 400)

    def test_nor_is_one_kept_from_the_login_form(self):
        jawaban = self.client.post(reverse("accounts:login"), {"username": "bu\x00di", "password": "x"})
        self.assertEqual(jawaban.status_code, 200)
        self.assertIn("u:budi", GagalLogin.objects.values_list("kunci", flat=True))
        self.assertNotIn("\x00", "".join(A.objects.values_list("detail", flat=True)))


class BersihTests(TestCase):
    def setUp(self):
        bersih._hari = None

    def test_what_has_run_out_goes_and_the_rest_stays(self):
        kini = timezone.now()
        lama, baru = kini - datetime.timedelta(days=3), kini - datetime.timedelta(minutes=5)
        GagalLogin.objects.create(kunci="u:lama", sejak=lama)
        GagalLogin.objects.create(kunci="u:baru", sejak=baru)
        GagalLogin.objects.create(kunci="u:terkunci", sejak=lama, terkunci_sampai=kini + datetime.timedelta(minutes=5))
        RevokedToken.objects.create(jti="lama", expires_at=lama)
        RevokedToken.objects.create(jti="baru", expires_at=kini + datetime.timedelta(days=1))
        Session.objects.create(session_key="lama", session_data="", expire_date=lama)
        Session.objects.create(session_key="baru", session_data="", expire_date=kini + datetime.timedelta(days=1))
        bersih.bersihkan_harian()
        self.assertEqual(set(GagalLogin.objects.values_list("kunci", flat=True)), {"u:baru", "u:terkunci"})
        self.assertEqual(RevokedToken.objects.get().jti, "baru")
        self.assertEqual(Session.objects.get().session_key, "baru")

    def test_hacking_activity_has_a_limit(self):
        A.objects.bulk_create([A(ip="203.0.113.9", jenis="xss", detail=str(i)) for i in range(8)])
        A.objects.filter(detail="7").update(waktu=timezone.now() - datetime.timedelta(days=keamanan.SIMPAN_HARI + 1))
        with mock.patch.object(keamanan, "SIMPAN_MAKS", 5):
            keamanan.bersihkan()
        self.assertEqual(set(A.objects.values_list("detail", flat=True)), {"2", "3", "4", "5", "6"})

    def test_once_a_day(self):
        with mock.patch.object(bersih, "call_command") as perintah:
            bersih.bersihkan_harian()
            bersih.bersihkan_harian()
            self.assertEqual(perintah.call_count, 1)
            bersih.bersihkan_harian(timezone.now() + datetime.timedelta(days=1))
            self.assertEqual(perintah.call_count, 2)

    def test_the_scheduler_does_it(self):
        class Berhenti(Exception):
            pass

        with mock.patch("accounts.management.commands.backup_otomatis.time.sleep", side_effect=Berhenti), \
                mock.patch.object(bersih, "bersihkan_harian") as kerja, self.assertRaises(Berhenti):
            call_command("backup_otomatis", terus=True, verbosity=0)
        kerja.assert_called_once_with()


class SatuanTidakKembaliTests(TestCase):
    def test_only_an_empty_table_is_filled(self):
        with mock.patch("sys.stdout"):
            call_command("impor_satuan", bila_kosong=True)
            satuan = Satuan.objects.first()
            lama, jumlah = satuan.nama, Satuan.objects.count()
            self.assertGreater(jumlah, 0)
            Satuan.objects.filter(pk=satuan.pk).update(nama="Nama Baru")
            Satuan.objects.last().delete()
            call_command("impor_satuan", bila_kosong=True)
        self.assertEqual(Satuan.objects.count(), jumlah - 1)
        self.assertFalse(Satuan.objects.filter(nama=lama).exists())


class VpnTanpaPasswordTests(TestCase):
    @override_settings(DEBUG=False)
    def test_a_vpn_address_signs_nobody_in(self):
        from django.contrib.auth.models import Group

        from accounts import roles
        from accounts.models import VpnPeer

        anggota = User.objects.create_user("anggota")
        anggota.groups.add(Group.objects.get_or_create(name=roles.GROUP_NAMES["tim_perbaikan"])[0])
        VpnPeer.objects.create(user=anggota, peer_name="p", client_ip="10.13.0.9/32")
        self.client.get("/login/", REMOTE_ADDR="10.13.0.9")
        self.assertNotIn("_auth_user_id", self.client.session)
