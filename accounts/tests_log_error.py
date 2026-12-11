"""Log Error menu: unhandled exceptions are stored and shown to superusers."""
import datetime
import logging
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts import keamanan, log_error
from accounts.models import LogError


def _meledak(*args, **kwargs):
    raise RuntimeError("bom waktu")


class TangkapErrorTests(TestCase):
    def setUp(self):
        keamanan.segarkan_blokir()
        keamanan.lupakan_pemeliharaan()
        self.root = User.objects.create_superuser(username="root", password="rahasia-123")
        self.client.login(username="root", password="rahasia-123")
        self.client.raise_request_exception = False

    def test_unhandled_exception_is_stored(self):
        with mock.patch("accounts.keamanan_views._aktivitas", _meledak):
            respon = self.client.get(reverse("accounts:keamanan"), {"ip": "1.2"}, REMOTE_ADDR="10.9.8.7")
        self.assertEqual(respon.status_code, 500)
        log = LogError.objects.get()
        self.assertEqual(log.jenis, "RuntimeError")
        self.assertEqual(log.pesan, "bom waktu")
        self.assertEqual(log.metode, "GET")
        self.assertEqual(log.path, "/keamanan/?ip=1.2")
        self.assertEqual(log.ip, "10.9.8.7")
        self.assertEqual(log.user, self.root)
        self.assertIn("_meledak", log.traceback)
        self.assertIn("Traceback", log.traceback)

    def test_a_logged_server_error_without_exception_is_not_stored(self):
        # 5xx responses the app returns on purpose (maintenance) are no bugs.
        logging.getLogger("django.request").error("Service Unavailable: /x/")
        self.assertFalse(LogError.objects.exists())

    def test_a_failing_store_does_not_break_the_response(self):
        with mock.patch("accounts.keamanan_views._aktivitas", _meledak), \
                mock.patch.object(LogError.objects, "create", side_effect=RuntimeError("db mati")):
            respon = self.client.get(reverse("accounts:keamanan"))
        self.assertEqual(respon.status_code, 500)

    def test_old_entries_are_cleaned_up(self):
        lama = LogError.objects.create(jenis="X", pesan="lama")
        LogError.objects.filter(pk=lama.pk).update(waktu=timezone.now() - datetime.timedelta(days=log_error.SIMPAN_HARI + 1))
        with mock.patch.object(log_error, "_hitung", log_error.BERSIHKAN_SETIAP - 1), \
                mock.patch("accounts.keamanan_views._aktivitas", _meledak):
            self.client.get(reverse("accounts:keamanan"))
        self.assertFalse(LogError.objects.filter(pk=lama.pk).exists())
        self.assertEqual(LogError.objects.count(), 1)


class MenuLogErrorTests(TestCase):
    def setUp(self):
        keamanan.segarkan_blokir()
        keamanan.lupakan_pemeliharaan()
        self.root = User.objects.create_superuser(username="root", password="rahasia-123")

    def test_superuser_only(self):
        admin = User.objects.create_user(username="admin1", password="rahasia-123")
        admin.groups.add(Group.objects.get(name="Admin"))
        self.client.login(username="admin1", password="rahasia-123")
        self.assertNotEqual(self.client.get(reverse("accounts:log_error")).status_code, 200)
        self.assertNotContains(self.client.get(reverse("accounts:dashboard")), reverse("accounts:log_error"))
        self.client.post(reverse("accounts:log_error_hapus_semua"))
        LogError.objects.create(jenis="X", pesan="tetap")
        self.client.post(reverse("accounts:log_error_hapus_semua"))
        self.assertTrue(LogError.objects.exists())

    def test_menu_sits_after_backup(self):
        self.client.login(username="root", password="rahasia-123")
        html = self.client.get(reverse("accounts:dashboard")).content.decode()
        backup = html.index(reverse("accounts:backup"))
        log = html.index(f'href="{reverse("accounts:log_error")}"')
        hacking = html.index(f'href="{reverse("accounts:keamanan")}"')
        self.assertLess(backup, log)
        self.assertLess(log, hacking)
        self.assertIn("Log Error", html)

    def test_list_shows_errors_with_traceback_and_filters(self):
        LogError.objects.create(jenis="ValueError", pesan="angka salah", path="/a/", metode="POST",
                                traceback="Traceback (most recent call last):\n  File x\nValueError: angka salah")
        LogError.objects.create(jenis="KeyError", pesan="'kunci'", path="/b/", metode="GET", traceback="tb")
        self.client.login(username="root", password="rahasia-123")
        halaman = self.client.get(reverse("accounts:log_error"))
        self.assertContains(halaman, "ValueError")
        self.assertContains(halaman, "KeyError")
        self.assertContains(halaman, "Traceback (most recent call last):")
        cari = self.client.get(reverse("accounts:log_error"), {"q": "angka"})
        self.assertContains(cari, "ValueError")
        self.assertNotContains(cari, "KeyError")

    def test_delete_one_and_all(self):
        a = LogError.objects.create(jenis="A", pesan="a")
        LogError.objects.create(jenis="B", pesan="b")
        self.client.login(username="root", password="rahasia-123")
        respon = self.client.post(reverse("accounts:log_error_hapus", args=[a.pk]))
        self.assertRedirects(respon, reverse("accounts:log_error"))
        self.assertEqual(list(LogError.objects.values_list("jenis", flat=True)), ["B"])
        self.client.post(reverse("accounts:log_error_hapus_semua"))
        self.assertFalse(LogError.objects.exists())
        self.assertEqual(self.client.get(reverse("accounts:log_error_hapus_semua")).status_code, 405)


class TangkapErrorAsgiTests(TestCase):
    """Production runs Django under ASGI (django-bolt): errors reach the store there too.

    Django turns the exception into the 500 page in a worker thread with its
    own connection; on the test's SQLite that connection is locked out by the
    test transaction, so only the hand-over to the store is checked here.
    """

    async def test_unhandled_exception_under_asgi_reaches_the_store(self):
        from asgiref.sync import sync_to_async

        await sync_to_async(keamanan.segarkan_blokir)()
        await sync_to_async(keamanan.lupakan_pemeliharaan)()
        await sync_to_async(User.objects.create_superuser)(username="root", password="rahasia-123")
        await self.async_client.alogin(username="root", password="rahasia-123")
        self.async_client.raise_request_exception = False
        with mock.patch("accounts.keamanan_views._aktivitas", _meledak), \
                mock.patch("accounts.log_error._simpan") as simpan:
            respon = await self.async_client.get(reverse("accounts:keamanan"))
        self.assertEqual(respon.status_code, 500)
        simpan.assert_called_once()
        record = simpan.call_args.args[0]
        self.assertIs(record.exc_info[0], RuntimeError)
        self.assertEqual(record.request.path, reverse("accounts:keamanan"))
