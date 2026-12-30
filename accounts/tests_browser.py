"""The shared page scripts in a real browser (Google Chrome, headless).

Skipped where Playwright or Chrome isn't there; to run them:
    uv run --with playwright python manage.py test accounts.tests_browser
"""
import os
import re
import threading
import unittest
from unittest import mock

from django.contrib.auth.models import Group
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.handlers.wsgi import WSGIHandler
from django.test import Client
from django.urls import reverse

from accounts import roles
from accounts.models import Anggota, DraftPemeriksaan, KmJadwal, Laporan, PemeriksaanGolonganB, PemeriksaanGolonganBItem, Satuan
from accounts.tests_bantu import akun
from fleet.models import Servis, Vehicle

try:
    from playwright.sync_api import Error as PlaywrightError, expect, sync_playwright
except ImportError:
    sync_playwright = None

FORM = "Alpine.$data(document.querySelector('main form'))"
KETERANGAN = "[name=alat_2_keterangan]"


@unittest.skipIf(sync_playwright is None, "Playwright tidak terpasang")
class BrowserTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        # Playwright's sync API keeps an event loop running in this thread,
        # which Django would take for async code.
        izin = mock.patch.dict(os.environ, {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"})
        izin.start()
        cls.addClassCleanup(izin.stop)
        # The in-memory test database is one connection for all of the server's
        # threads: one request at a time, or their transactions mix.
        kunci, asli = threading.Lock(), WSGIHandler.__call__

        def bergiliran(handler, environ, start_response):
            with kunci:
                return asli(handler, environ, start_response)
        antre = mock.patch.object(WSGIHandler, "__call__", bergiliran)
        antre.start()
        cls.addClassCleanup(antre.stop)
        super().setUpClass()
        main = sync_playwright().start()
        cls.addClassCleanup(main.stop)
        try:
            cls.browser = main.chromium.launch(channel="chrome")
        except PlaywrightError:
            raise unittest.SkipTest("Google Chrome tidak terpasang")
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        for nama in roles.GROUP_NAMES.values():  # a live server's tests empty the database, migrations' rows too
            Group.objects.get_or_create(name=nama)
        self.satuan = Satuan.objects.create(nama="YON UJI")
        self.ketua = akun("ketua", "ketua_tim")
        self.tim = akun("tim1", "tim_pemeriksaan")
        Anggota.add_root(user=self.ketua).add_child(user=self.tim)
        self.vehicle = Vehicle.objects.create(nopol="B 1 UJI", merek="HINO", group_kendaraan="B")

    def _biodata(self):
        Laporan.objects.create(
            akun=self.tim, nip="1", nama="A", pangkat="P", jabatan="J", satuan=self.satuan, foto="x.jpg",
        )

    def _buka(self, user, nama):
        """The page ``nama`` as ``user``, in a browser window of its own with a clock the test moves."""
        client = Client()
        client.force_login(user)
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        self.context.add_cookies([
            {"name": "sessionid", "value": client.cookies["sessionid"].value, "url": self.live_server_url},
        ])
        page = self.context.new_page()
        self.addCleanup(self._tutup, page)
        page.set_default_timeout(8000)
        page.clock.install()
        page.goto(self.live_server_url + reverse(nama))
        return page

    def _tutup(self, page):
        """Closed once nothing is under way: the database is emptied next."""
        page.wait_for_load_state("networkidle")
        self.context.close()

    def _menu(self, page, nama):
        url = reverse(nama)
        page.locator(f"aside a[href='{url}']").evaluate("a => a.click()")
        page.wait_for_url(self.live_server_url + url)

    def _pindai(self, page):
        """Form Pemeriksaan with the vehicle chosen, its draft loaded."""
        page.evaluate(FORM + ".lookupNopol('B 1 UJI')")
        page.wait_for_function(FORM + ".draftReady")

    # --- menus -------------------------------------------------------------

    def test_a_locked_menu_opens_the_notice_and_nothing_else(self):
        page = self._buka(self.tim, "accounts:info_profile")
        diminta = []
        page.on("request", lambda r: "/static/" in r.url or diminta.append(r.url))
        page.locator(f"aside a[href='{reverse('accounts:pemeriksaan')}']").evaluate("a => a.click()")
        page.wait_for_function("Alpine.$data(document.body).profilPopup")
        page.wait_for_timeout(300)
        self.assertEqual(diminta, [])
        self.assertTrue(page.url.endswith(reverse("accounts:info_profile")))

    # --- the dashboard's vehicle list ----------------------------------------

    def test_a_service_is_recorded_from_the_perlu_servis_card(self):
        KmJadwal.objects.update_or_create(komponen="KM Kendaraan", defaults={"interval_km": 5000})
        Vehicle.objects.update(ditambahkan_oleh=self.ketua)
        self._biodata()
        PemeriksaanGolonganB.objects.create(
            pemeriksa=Laporan.objects.get(), vehicle=self.vehicle, pembagian_kelas="1", eselon_reparasi="1",
            macam_pemeriksaan="tehnis", buku_jalan="ada", km_kendaraan=9000,
        )
        page = self._buka(self.ketua, "accounts:dashboard")
        jumlah = page.locator("section:visible button", has_text="Perlu Servis").locator("p").nth(1)
        expect(jumlah).to_have_text("1")
        jumlah.click()
        page.locator("button:visible", has_text="Daftar kendaraan").click()
        modal = page.locator("#dashboard-modal-body")
        expect(modal).to_contain_text("9000 km sejak awal")
        modal.get_by_role("button", name="Catat Servis").click()
        modal.locator("[name=jenis_servis]").fill("Ganti oli")
        modal.locator("[name=km]").fill("9.100")
        modal.get_by_role("button", name="Simpan").click()
        expect(modal).to_contain_text("sudah dicatat")
        modal.get_by_role("button", name="Kembali ke daftar").click()
        expect(modal).to_contain_text("Tidak ada data.")
        # Closed: the page reads its numbers again.
        with page.expect_navigation():
            modal.get_by_role("button", name="Tutup").click()
        expect(jumlah).to_have_text("0")
        self.assertEqual(Servis.objects.get().km, 9100)

    # --- Form Pemeriksaan's draft -------------------------------------------

    def test_what_was_typed_last_is_still_there_after_a_quick_look_elsewhere(self):
        self._biodata()
        page = self._buka(self.tim, "accounts:pemeriksaan")
        self._pindai(page)
        page.locator(KETERANGAN).evaluate("e => { e.value = 'LAMA'; e.dispatchEvent(new Event('input', {bubbles: true})) }")
        page.evaluate(FORM + ".saveDraft()")
        page.locator(KETERANGAN).evaluate("e => { e.value = 'BARU'; e.dispatchEvent(new Event('input', {bubbles: true})) }")
        self._menu(page, "accounts:history")
        self._menu(page, "accounts:pemeriksaan")  # reopens the vehicle by itself
        page.wait_for_function(FORM + ".draftResumed")
        self.assertEqual(page.locator(KETERANGAN).input_value(), "BARU")

    def test_nothing_keeps_running_once_the_form_is_left(self):
        self._biodata()
        page = self._buka(self.tim, "accounts:pemeriksaan")
        self._pindai(page)
        self._menu(page, "accounts:history")
        page.wait_for_load_state("networkidle")
        diminta = []
        page.on("request", lambda r: "/static/" in r.url or diminta.append(r.url))
        page.clock.run_for(65_000)
        page.wait_for_timeout(300)
        self.assertEqual(diminta, [])

    def test_back_opens_the_form_on_its_vehicle_again(self):
        self._biodata()
        page = self._buka(self.tim, "accounts:pemeriksaan")
        self._pindai(page)
        page.locator(KETERANGAN).evaluate("e => { e.value = 'BARU'; e.dispatchEvent(new Event('input', {bubbles: true})) }")
        self._menu(page, "accounts:history")
        galat = []
        page.on("pageerror", lambda e: galat.append(str(e)))
        page.go_back()
        page.wait_for_function(f"window.Alpine && {FORM}.draftResumed")
        self.assertEqual(page.evaluate(FORM + ".kendaraan.nopol"), "B 1 UJI")
        self.assertEqual(page.locator(KETERANGAN).input_value(), "BARU")
        self.assertEqual(galat, [])
        # No copy of a page is left in the tab, for after logging out.
        self.assertIsNone(page.evaluate("sessionStorage.getItem('htmx-history-cache')"))

    def test_the_draft_goes_on_after_a_save_that_failed(self):
        self._biodata()
        page = self._buka(self.tim, "accounts:pemeriksaan")
        self._pindai(page)
        page.route("**" + reverse("accounts:pemeriksaan"), lambda r: r.fulfill(status=500, body="x"))
        page.evaluate("() => { const f = document.querySelector('main form'); " + FORM + ".clearDraft(); f.noValidate = true; f.requestSubmit(); }")
        expect(page.locator("#server-sibuk")).to_be_visible()
        page.locator(KETERANGAN).evaluate("e => { e.value = 'SESUDAH'; e.dispatchEvent(new Event('input', {bubbles: true})) }")
        with page.expect_response(re.compile("/draft/")):
            page.clock.run_for(11_000)
        self.assertEqual(DraftPemeriksaan.objects.get().data["alat_2_keterangan"], "SESUDAH")

    def test_a_checklist_that_did_not_load_leaves_the_draft_alone(self):
        self._biodata()
        DraftPemeriksaan.objects.create(vehicle=self.vehicle, pemeriksa=self.tim, data={"alat_2_keterangan": "LAMA"})
        page = self._buka(self.tim, "accounts:info_profile")
        page.route("**/pemeriksaan/checklist/**", lambda r: r.fulfill(status=500, body="x"))
        with page.expect_response(re.compile("/checklist/")):
            self._menu(page, "accounts:pemeriksaan")
        page.clock.run_for(11_000)
        page.wait_for_timeout(300)
        self.assertEqual(DraftPemeriksaan.objects.get().data, {"alat_2_keterangan": "LAMA"})

    def test_a_repair_typed_last_is_still_there_too(self):
        self._biodata()
        self.tim.groups.set([Group.objects.get(name=roles.GROUP_NAMES["tim_perbaikan"])])
        hasil = PemeriksaanGolonganB.objects.create(
            pemeriksa=Laporan.objects.get(akun=self.tim), vehicle=self.vehicle, pembagian_kelas="1", eselon_reparasi="1", macam_pemeriksaan="tehnis",
            kesimpulan="perlu_perbaikan",
        )
        item = PemeriksaanGolonganBItem.objects.create(pemeriksaan=hasil, nomor=1, nama_alat="Motor", kondisi="RR")
        page = self._buka(self.tim, "accounts:perbaikan")
        page.evaluate(FORM + ".muat('B 1 UJI')")
        page.wait_for_function(FORM + ".draftReady")
        isian = page.locator(f"[name=perbaikan_{item.pk}_keterangan]")
        isian.evaluate("e => { e.value = 'BARU'; e.dispatchEvent(new Event('input', {bubbles: true})) }")
        self._menu(page, "accounts:history")
        self._menu(page, "accounts:perbaikan")
        page.wait_for_function(FORM + ".draftResumed")
        self.assertEqual(isian.input_value(), "BARU")

    # --- answers that are refused -------------------------------------------

    def _kirim_password(self, page):
        for i, nilai in enumerate(("rahasia-123", "Baru-12345", "Baru-12345")):
            page.locator("main form input[type=password]").nth(i).fill(nilai)
        page.locator("main form button[type=submit]").click()

    def test_a_refused_form_says_so(self):
        page = self._buka(self.ketua, "accounts:ganti_password")
        # Signed in again in another tab: this page's token is no longer good.
        self.context.add_cookies([{"name": "csrftoken", "value": "x" * 32, "url": self.live_server_url}])
        self._kirim_password(page)
        dialog = page.locator("#server-sibuk")
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text("Kode 403")
        expect(dialog).to_contain_text("Muat ulang")
        # Sending the same again can't help.
        self.assertTrue(dialog.locator("[data-sibuk-ulang]").evaluate("e => e.hidden"))
        self.ketua.refresh_from_db()
        self.assertTrue(self.ketua.check_password("rahasia-123"))

    def test_a_server_error_still_offers_to_try_again(self):
        page = self._buka(self.ketua, "accounts:ganti_password")
        url = "**" + reverse("accounts:ganti_password")
        page.route(url, lambda r: r.fulfill(status=503, body="x"))
        self._kirim_password(page)
        ulang = page.locator("#server-sibuk [data-sibuk-ulang]")
        expect(ulang).to_be_visible()
        page.unroute(url)
        with page.expect_response(lambda r: r.request.method == "POST"):
            ulang.click()
        self.ketua.refresh_from_db()
        self.assertTrue(self.ketua.check_password("Baru-12345"))

    # --- the session ended ----------------------------------------------------

    def _halaman_login(self, page):
        page.wait_for_url(re.compile(reverse("accounts:login")))
        page.wait_for_function("window.Alpine && 'daftarOpen' in Alpine.$data(document.body)")
        self.assertEqual(page.locator("aside").count(), 0)

    def test_a_popup_leads_to_the_login_page(self):
        page = self._buka(self.ketua, "accounts:dashboard")
        self.context.clear_cookies()
        page.locator("aside a", has_text="Ganti Password").evaluate("a => a.click()")
        self._halaman_login(page)

    def test_a_menu_leads_to_the_login_page(self):
        page = self._buka(self.ketua, "accounts:dashboard")
        self.context.clear_cookies()
        page.locator(f"aside a[href='{reverse('accounts:history')}']").evaluate("a => a.click()")
        self._halaman_login(page)

    def test_the_dashboard_refreshing_itself_leads_to_the_login_page(self):
        page = self._buka(self.ketua, "accounts:dashboard")
        self.context.clear_cookies()
        page.clock.run_for(11_000)
        self._halaman_login(page)
