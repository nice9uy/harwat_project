"""Ganti Password in a popup: the sidebar menu opens it over the page the
user is on; the full page stays for the forced change after logging in with
the default password (WajibGantiPasswordMiddleware)."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

HTMX = {"HTTP_HX_REQUEST": "true"}


class GantiPasswordPopupTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username="root", password="lama-123")
        self.client.login(username="root", password="lama-123")
        self.url = reverse("accounts:ganti_password")

    def test_menu_membuka_popup(self):
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, f'hx-get="{self.url}"')
        self.assertContains(response, 'hx-target="#ganti-password-modal-body"')
        self.assertContains(response, 'id="ganti-password-modal-body"')

    def test_popup_berisi_form_saja(self):
        response = self.client.get(self.url, **HTMX)
        self.assertNotContains(response, "<html")
        self.assertContains(response, f'hx-post="{self.url}"')
        for nama in ("old_password", "new_password1", "new_password2"):
            self.assertContains(response, f'name="{nama}"')

    def test_simpan_dari_popup_memuat_ulang_halaman(self):
        response = self.client.post(self.url, {
            "old_password": "lama-123", "new_password1": "baru-456", "new_password2": "baru-456",
        }, **HTMX)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["HX-Refresh"], "true")
        self.assertTrue(User.objects.get(pk=self.user.pk).check_password("baru-456"))
        # Still signed in on the page the popup was opened over.
        self.assertEqual(self.client.get(reverse("accounts:dashboard")).status_code, 200)

    def test_salah_tetap_di_popup(self):
        response = self.client.post(self.url, {
            "old_password": "salah", "new_password1": "baru-456", "new_password2": "baru-456",
        }, **HTMX)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "<html")
        self.assertContains(response, f'hx-post="{self.url}"')
        self.assertTrue(User.objects.get(pk=self.user.pk).check_password("lama-123"))

    def test_halaman_penuh_tetap_ada(self):
        response = self.client.get(self.url)
        self.assertContains(response, "<html")
        self.assertContains(response, 'name="old_password"')
