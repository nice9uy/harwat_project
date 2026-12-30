from django.conf import settings
from django.contrib.auth.models import User
from django.test import TransactionTestCase

from django_bolt.auth import create_token_pair
from django_bolt.testing import TestClient

from accounts.keamanan import klaim_token
from fleet.api import api
from fleet.models import Vehicle


def _auth_headers(user):
    pair = create_token_pair(user, secret=settings.SECRET_KEY, method="pwd", claims=klaim_token(user))
    return {"Authorization": f"Bearer {pair.access_token}"}


class VehicleApiAuthTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username="root1", password="rahasia-123")

    def test_list_without_token_returns_401(self):
        with TestClient(api) as client:
            response = client.get("/api/vehicles")
        self.assertEqual(response.status_code, 401)

    def test_only_a_superuser_reaches_the_vehicles(self):
        biasa = User.objects.create_user(username="teknisi9", password="rahasia-123")
        with TestClient(api) as client:
            self.assertEqual(client.get("/api/vehicles", headers=_auth_headers(biasa)).status_code, 403)
            response = client.post("/api/vehicles", headers=_auth_headers(biasa), json={"nopol": "B 1 API", "merek": "Uji"})
            self.assertEqual(response.status_code, 403)
            self.assertEqual(client.get("/api/vehicles", headers=_auth_headers(self.user)).status_code, 200)
        self.assertFalse(Vehicle.objects.filter(nopol="B 1 API").exists())

    def test_create_without_token_returns_401(self):
        with TestClient(api) as client:
            response = client.post("/api/vehicles", json={"nopol": "B 1234 AB"})
        self.assertEqual(response.status_code, 401)


class VehicleApiCrudTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username="root1", password="rahasia-123")
        self.headers = _auth_headers(self.user)

    def test_create_list_retrieve_update_delete_round_trip(self):
        with TestClient(api) as client:
            create_response = client.post(
                "/api/vehicles",
                headers=self.headers,
                json={
                    "nopol": "B 1234 AB",
                    "jenis": "mobil",
                    "merek": "Toyota Avanza",
                    "tahun": 2021,
                    "status": "siap_pakai",
                    "penanggung_jawab": "Siti Amalia",
                },
            )
            self.assertEqual(create_response.status_code, 201)
            vehicle_id = create_response.json()["id"]

            list_response = client.get("/api/vehicles", headers=self.headers)
            self.assertEqual(list_response.status_code, 200)
            self.assertEqual(len(list_response.json()), 1)

            retrieve_response = client.get(f"/api/vehicles/{vehicle_id}", headers=self.headers)
            self.assertEqual(retrieve_response.status_code, 200)
            self.assertEqual(retrieve_response.json()["nopol"], "B 1234 AB")

            update_response = client.put(
                f"/api/vehicles/{vehicle_id}",
                headers=self.headers,
                json={
                    "nopol": "B 1234 AB",
                    "jenis": "mobil",
                    "merek": "Toyota Veloz",
                    "tahun": 2021,
                    "penanggung_jawab": "Siti Amalia",
                },
            )
            self.assertEqual(update_response.status_code, 200)
            self.assertEqual(update_response.json()["merek"], "Toyota Veloz")

            delete_response = client.delete(f"/api/vehicles/{vehicle_id}", headers=self.headers)
            self.assertEqual(delete_response.status_code, 204)

        self.assertEqual(Vehicle.objects.count(), 0)

    def test_retrieve_nonexistent_returns_404(self):
        with TestClient(api) as client:
            response = client.get("/api/vehicles/9999", headers=self.headers)
        self.assertEqual(response.status_code, 404)

    def test_create_duplicate_nopol_returns_409(self):
        Vehicle.objects.create(
            nopol="B 1234 AB", jenis=Vehicle.Jenis.MOBIL, merek="Toyota Avanza",
            tahun=2021, status=Vehicle.Status.SIAP_PAKAI,
            penanggung_jawab="Siti Amalia",
        )
        with TestClient(api) as client:
            response = client.post(
                "/api/vehicles",
                headers=self.headers,
                json={
                    "nopol": "B 1234 AB",
                    "jenis": "mobil",
                    "merek": "Toyota Avanza 2",
                    "tahun": 2022,
                    "status": "siap_pakai",
                    "penanggung_jawab": "Budi Santoso",
                },
            )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Vehicle.objects.count(), 1)

    def test_status_sent_with_a_new_vehicle_is_ignored(self):
        with TestClient(api) as client:
            response = client.post(
                "/api/vehicles",
                headers=self.headers,
                json={
                    "nopol": "B 7777 ZZ",
                    "jenis": "mobil",
                    "merek": "Toyota Avanza",
                    "tahun": 2021,
                    "status": "dalam_perbaikan",
                    "penanggung_jawab": "Siti Amalia",
                },
            )
        # Never inspected: Siap, whatever is sent.
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "siap_pakai")
        self.assertEqual(Vehicle.objects.get().status, "siap_pakai")

    def test_create_with_invalid_jenis_choice_returns_422(self):
        with TestClient(api) as client:
            response = client.post(
                "/api/vehicles",
                headers=self.headers,
                json={
                    "nopol": "B 7778 ZZ",
                    "jenis": "spaceship",
                    "merek": "Toyota Avanza",
                    "tahun": 2021,
                    "status": "siap_pakai",
                    "penanggung_jawab": "Siti Amalia",
                },
            )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(Vehicle.objects.count(), 0)

    def test_create_with_negative_tahun_returns_422_not_409(self):
        with TestClient(api) as client:
            response = client.post(
                "/api/vehicles",
                headers=self.headers,
                json={
                    "nopol": "B 7779 ZZ",
                    "jenis": "mobil",
                    "merek": "Toyota Avanza",
                    "tahun": -5,
                    "status": "siap_pakai",
                    "penanggung_jawab": "Siti Amalia",
                },
            )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(Vehicle.objects.count(), 0)

    def test_partial_update_not_available(self):
        vehicle = Vehicle.objects.create(
            nopol="B 5555 CD", jenis=Vehicle.Jenis.MOBIL, merek="Test",
            tahun=2020, status=Vehicle.Status.SIAP_PAKAI,
            penanggung_jawab="Test",
        )
        with TestClient(api) as client:
            response = client.patch(f"/api/vehicles/{vehicle.id}", headers=self.headers, json={"merek": "Lain"})
        self.assertEqual(response.status_code, 404)


class FleetSummaryApiTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username="root1", password="rahasia-123")
        self.headers = _auth_headers(self.user)

    def test_summary_is_for_a_superuser(self):
        biasa = User.objects.create_user(username="teknisi1", password="rahasia-123")
        with TestClient(api) as client:
            self.assertEqual(client.get("/api/fleet/summary", headers=_auth_headers(biasa)).status_code, 403)
            # Read from the database: a token outlives the account's role.
            User.objects.filter(pk=self.user.pk).update(is_active=False)
            self.assertEqual(client.get("/api/fleet/summary", headers=self.headers).status_code, 403)

    def test_summary_without_token_returns_401(self):
        with TestClient(api) as client:
            response = client.get("/api/fleet/summary")
        self.assertEqual(response.status_code, 401)

    def test_summary_matches_get_fleet_summary(self):
        Vehicle.objects.create(
            nopol="B 9021 XY", jenis=Vehicle.Jenis.TRUK, merek="Hino Dutro",
            tahun=2019, status=Vehicle.Status.SIAP_PAKAI,
            penanggung_jawab="Budi Santoso",
        )
        Vehicle.objects.create(
            nopol="B 4412 KM", jenis=Vehicle.Jenis.JEEP, merek="Jeep Wrangler",
            tahun=2020, status=Vehicle.Status.DALAM_PERBAIKAN,
            penanggung_jawab="Siti Amalia",
        )
        with TestClient(api) as client:
            response = client.get("/api/fleet/summary", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"total": 2, "ready": 1, "in_repair": 1, "due_soon": 0},
        )

    def test_summary_on_empty_fleet(self):
        with TestClient(api) as client:
            response = client.get("/api/fleet/summary", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"total": 0, "ready": 0, "in_repair": 0, "due_soon": 0},
        )


class VehicleApiGolonganBFieldsTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username="root1", password="rahasia-123")
        self.headers = _auth_headers(self.user)

    def test_list_includes_vehicle_saved_with_only_table_fields(self):
        Vehicle.objects.create(
            nopol="B 1234 AB", merek="Toyota Avanza",
            no_chasis="MHFXX123", no_mesin="W04DTR456",
        )
        with TestClient(api) as client:
            response = client.get("/api/vehicles", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        vehicle = response.json()[0]
        self.assertIsNone(vehicle["tahun"])
        self.assertEqual(vehicle["no_chasis"], "MHFXX123")
        self.assertEqual(vehicle["no_mesin"], "W04DTR456")


class VehicleApiUpdateTests(TransactionTestCase):
    """PUT /api/vehicles/{id} keeps to the web form's rules on group and status."""

    def setUp(self):
        self.headers = _auth_headers(User.objects.create_superuser(username="root1", password="rahasia-123"))
        self.vehicle = Vehicle.objects.create(
            nopol="B 1 DSL", merek="Hino", group_kendaraan="diesel", status=Vehicle.Status.DALAM_PERBAIKAN,
        )

    def _put(self, **data):
        with TestClient(api) as client:
            response = client.put(
                f"/api/vehicles/{self.vehicle.pk}", headers=self.headers,
                json={"nopol": "B 1 DSL", "merek": "Hino", **data},
            )
        self.vehicle.refresh_from_db()
        return response

    def _periksa(self):
        from accounts.models import Laporan, PemeriksaanDiesel, Satuan

        orang = Laporan.objects.create(
            nip="1", nama="U", pangkat="P", jabatan="J", satuan=Satuan.objects.create(nama="S"), foto="x.jpg",
        )
        PemeriksaanDiesel.objects.create(pemeriksa=orang, vehicle=self.vehicle)

    def test_group_of_an_inspected_vehicle_cannot_be_changed(self):
        self._periksa()
        response = self._put(group_kendaraan="bermotor", merek="Isuzu")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.vehicle.group_kendaraan, "diesel")
        self.assertEqual(self.vehicle.merek, "Hino")

    def test_inspected_vehicle_can_be_updated_with_its_own_group(self):
        self._periksa()
        response = self._put(group_kendaraan="diesel", merek="Isuzu")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.vehicle.merek, "Isuzu")

    def test_group_can_be_changed_before_any_inspection(self):
        response = self._put(group_kendaraan="bermotor")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.vehicle.group_kendaraan, "bermotor")

    def test_group_left_out_stays_as_it_is(self):
        response = self._put(merek="Isuzu")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["group_kendaraan"], "diesel")
        self.assertEqual(self.vehicle.group_kendaraan, "diesel")

    def test_unknown_group_returns_422(self):
        self.assertEqual(self._put(group_kendaraan="pisang").status_code, 422)
        self.assertEqual(self.vehicle.group_kendaraan, "diesel")

    def test_status_sent_is_ignored(self):
        response = self._put(status="siap_pakai")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "dalam_perbaikan")
        self.assertEqual(self.vehicle.status, "dalam_perbaikan")

    def test_status_left_out_stays_as_it_is(self):
        self.assertEqual(self._put().status_code, 200)
        self.assertEqual(self.vehicle.status, "dalam_perbaikan")


class VehicleUpdateRaceTests(TransactionTestCase):
    """A status set while an API update is under way is not written over."""

    def test_status_set_meanwhile_is_kept(self):
        from unittest import mock

        from fleet import api as fleet_api

        root = User.objects.create_superuser(username="root-api", password="rahasia-123")
        vehicle = Vehicle.objects.create(nopol="B 77 API", merek="Hino")
        asli = fleet_api.VehicleViewSet.perform_update

        async def sela(viewset, obj):
            await Vehicle.objects.filter(pk=vehicle.pk).aupdate(status="dalam_perbaikan")
            return await asli(viewset, obj)
        with mock.patch.object(fleet_api.VehicleViewSet, "perform_update", sela), TestClient(api) as client:
            response = client.put(
                f"/api/vehicles/{vehicle.pk}", json={"nopol": "B 77 API", "merek": "Isuzu"},
                headers=_auth_headers(root),
            )
        self.assertEqual(response.status_code, 200)
        vehicle.refresh_from_db()
        self.assertEqual((vehicle.merek, vehicle.status), ("Isuzu", "dalam_perbaikan"))
