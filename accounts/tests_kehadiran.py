"""Users online (accounts.kehadiran): noted per signed-in request, counted on
the Server page, removed at logout."""
import datetime
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts import kehadiran
from accounts.models import KehadiranPengguna


class KehadiranTests(TestCase):
    def setUp(self):
        kehadiran._ditulis.clear()
        self.root = User.objects.create_superuser(username="root", password="rahasia-123")
        self.budi = User.objects.create_user(username="budi", password="rahasia-123")

    def _terakhir(self, user):
        return KehadiranPengguna.objects.get(user=user).terakhir

    def test_login_marks_user_online(self):
        self.client.login(username="budi", password="rahasia-123")
        self.assertTrue(KehadiranPengguna.objects.filter(user=self.budi).exists())

    def test_signed_in_request_noted(self):
        self.client.force_login(self.budi)
        KehadiranPengguna.objects.all().delete()
        kehadiran._ditulis.clear()
        self.client.get("/")
        self.assertTrue(KehadiranPengguna.objects.filter(user=self.budi).exists())

    def test_anonymous_request_not_noted(self):
        self.client.get(reverse("accounts:login"))
        self.assertFalse(KehadiranPengguna.objects.exists())

    def test_written_at_most_once_per_interval(self):
        lalu = timezone.now() - datetime.timedelta(minutes=3)
        with mock.patch("accounts.kehadiran.time.monotonic", return_value=1000.0):
            kehadiran.catat(self.budi)
        KehadiranPengguna.objects.filter(user=self.budi).update(terakhir=lalu)
        # Within JEDA_TULIS: no second write.
        with mock.patch("accounts.kehadiran.time.monotonic", return_value=1000.0 + kehadiran.JEDA_TULIS - 1):
            with self.assertNumQueries(0):
                kehadiran.catat(self.budi)
        self.assertEqual(self._terakhir(self.budi), lalu)
        # After it: written again.
        with mock.patch("accounts.kehadiran.time.monotonic", return_value=1000.0 + kehadiran.JEDA_TULIS):
            kehadiran.catat(self.budi)
        self.assertGreater(self._terakhir(self.budi), lalu)

    def test_logout_marks_user_offline(self):
        self.client.login(username="budi", password="rahasia-123")
        self.assertEqual(kehadiran.ringkasan()["online"], 1)
        self.client.post(reverse("accounts:logout"))
        self.assertEqual(kehadiran.ringkasan()["online"], 0)
        self.assertIsNotNone(KehadiranPengguna.objects.get(user=self.budi).keluar)
        self.assertNotIn(self.budi.pk, kehadiran._ditulis)

    def test_request_under_way_at_logout_does_not_bring_user_back(self):
        """Regression: a request that began before the logout and finished
        after it (in another process) wrote the user back online for 5 minutes."""
        self.client.login(username="budi", password="rahasia-123")
        mulai = timezone.now()  # that request begins...
        self.client.post(reverse("accounts:logout"))
        kehadiran._ditulis.clear()  # ...in a process that has not written budi lately
        kehadiran.catat(self.budi, waktu=mulai)  # ...and its middleware runs now
        self.assertEqual(kehadiran.ringkasan()["online"], 0)

    def test_middleware_notes_when_the_request_began(self):
        self.client.force_login(self.budi)
        kehadiran._ditulis.clear()
        sebelum = timezone.now()
        self.client.get(reverse("accounts:login"))
        terakhir = self._terakhir(self.budi)
        self.assertGreaterEqual(terakhir, sebelum)
        self.assertLessEqual(terakhir, timezone.now())

    def test_login_after_logout_counts_again(self):
        self.client.login(username="budi", password="rahasia-123")
        self.client.post(reverse("accounts:logout"))
        self.client.login(username="budi", password="rahasia-123")
        self.assertEqual(kehadiran.ringkasan()["online"], 1)

    def test_time_never_moves_back(self):
        kehadiran.catat(self.budi, paksa=True)
        baru = self._terakhir(self.budi)
        kehadiran.catat(self.budi, waktu=baru - datetime.timedelta(minutes=2), paksa=True)
        self.assertEqual(self._terakhir(self.budi), baru)

    def test_logout_without_a_row_leaves_user_offline(self):
        kehadiran.keluar(self.budi)
        self.assertEqual(kehadiran.ringkasan()["online"], 0)

    def test_summary_counts_recent_active_users_only(self):
        lama = User.objects.create_user(username="lama", password="x")
        nonaktif = User.objects.create_user(username="nonaktif", password="x", is_active=False)
        kini = timezone.now()
        KehadiranPengguna.objects.bulk_create([
            KehadiranPengguna(user=self.budi, terakhir=kini - datetime.timedelta(minutes=1)),
            KehadiranPengguna(user=lama, terakhir=kini - datetime.timedelta(minutes=kehadiran.ONLINE_MENIT + 1)),
            KehadiranPengguna(user=nonaktif, terakhir=kini),
        ])
        r = kehadiran.ringkasan()
        self.assertEqual(r["online"], 1)
        self.assertEqual(r["total"], 3)  # root, budi, lama
        self.assertEqual(r["persen"], 33.3)

    def test_failed_write_does_not_break_request(self):
        self.client.force_login(self.budi)
        kehadiran._ditulis.clear()
        with mock.patch.object(KehadiranPengguna.objects, "filter", side_effect=RuntimeError("db")), \
                self.assertLogs("accounts.kehadiran", "WARNING"):
            r = self.client.get(reverse("accounts:login"))
        self.assertLess(r.status_code, 500)

    def test_server_page_shows_count(self):
        self.client.login(username="root", password="rahasia-123")
        r = self.client.get(reverse("accounts:server_partial"))
        self.assertContains(r, "Pengguna Online")
        self.assertEqual(r.context["online"]["online"], 1)  # root itself
        self.assertContains(r, "dari 2 akun aktif")
