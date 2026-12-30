"""What every page shares (templates/base.html): htmx swaps pages instead of
reloading them, so a redirect meant for the whole page has to say so, and a
greyed-out menu has to be left alone by htmx. How it behaves in a browser:
tests_browser.py."""
from django.test import TestCase
from django.urls import reverse

from accounts.models import Anggota, Laporan, Satuan
from accounts.tests_bantu import akun

HTMX = {"HTTP_HX_REQUEST": "true"}


class SesiHabisTests(TestCase):
    """Not signed in (any more): the login page takes the whole window, never a popup's or a table's place."""

    def _tujuan(self, url, **header):
        response = self.client.get(url, **HTMX, **header)
        self.assertEqual(response.status_code, 204)
        return response["HX-Redirect"]

    def test_a_part_of_a_page_comes_back_to_that_page(self):
        tujuan = self._tujuan(
            reverse("accounts:dashboard_partial"),
            HTTP_HX_CURRENT_URL="http://testserver/dashboard/?matra=darat&tab=grafik",
        )
        self.assertEqual(tujuan, reverse("accounts:login") + "?next=/dashboard/%3Fmatra%3Ddarat%26tab%3Dgrafik")

    def test_a_menu_click_goes_on_to_that_menu(self):
        tujuan = self._tujuan(
            reverse("accounts:pengaturan"), HTTP_HX_BOOSTED="true", HTTP_HX_CURRENT_URL="http://testserver/dashboard/",
        )
        self.assertEqual(tujuan, f"{reverse('accounts:login')}?next={reverse('accounts:pengaturan')}")

    def test_a_form_comes_back_to_its_page_not_to_its_address(self):
        response = self.client.post(
            reverse("accounts:status_batal"), **HTMX, HTTP_HX_BOOSTED="true", HTTP_HX_CURRENT_URL="http://testserver/status/",
        )
        self.assertEqual(response["HX-Redirect"], f"{reverse('accounts:login')}?next=/status/")

    def test_another_sites_address_is_not_followed(self):
        for alamat in ("https://jahat.example/x", "", "javascript:alert(1)"):
            tujuan = self._tujuan(reverse("accounts:dashboard_partial"), HTTP_HX_CURRENT_URL=alamat)
            self.assertEqual(tujuan, reverse("accounts:login"), alamat)

    def test_a_plain_page_is_redirected_as_before(self):
        self.assertRedirects(
            self.client.get(reverse("accounts:dashboard")),
            f"{reverse('accounts:login')}?next={reverse('accounts:dashboard')}",
        )


class MenuTerlarangTests(TestCase):
    def test_a_popup_of_a_menu_no_longer_allowed_leaves_for_home(self):
        self.client.force_login(akun("admin1", "admin"))
        response = self.client.get(reverse("accounts:backup"), **HTMX)
        self.assertEqual((response.status_code, response["HX-Redirect"]), (204, reverse("accounts:dashboard")))
        # A menu click is a page of its own: htmx follows the redirect.
        self.assertRedirects(
            self.client.get(reverse("accounts:backup"), **HTMX, HTTP_HX_BOOSTED="true"), reverse("accounts:dashboard"),
        )


class MenuTerkunciTests(TestCase):
    def test_htmx_leaves_locked_menus_alone_until_the_profile_is_filled_in(self):
        user = akun("tim1", "tim_pemeriksaan")
        Anggota.add_root(user=akun("ketua", "ketua_tim")).add_child(user=user)
        self.client.force_login(user)
        url = reverse("accounts:info_profile")
        # Form Pemeriksaan and History, in the sidebar and in the phone's bar.
        self.assertContains(self.client.get(url), 'hx-boost="false" @click="$event.preventDefault(); profilPopup = true"', 4)
        Laporan.objects.create(
            akun=user, nip="1", nama="A", pangkat="P", jabatan="J", satuan=Satuan.objects.create(nama="X"), foto="x.jpg",
        )
        self.assertNotContains(self.client.get(url), "profilPopup = true")
