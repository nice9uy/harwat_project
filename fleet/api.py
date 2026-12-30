from typing import Annotated

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from django_bolt import BoltAPI
from django_bolt.param_functions import Header
from django_bolt.auth import IsAuthenticated, JWTAuthentication, extract_user_id_from_context
from django_bolt.exceptions import HTTPException
from django_bolt.serializers import Serializer, field
from django_bolt.views import CreateMixin, DestroyMixin, ListMixin, RetrieveMixin, UpdateMixin, ViewSet

from .models import Vehicle
from .services import get_fleet_summary

api = BoltAPI()

access_auth = JWTAuthentication(secret=settings.SECRET_KEY)


class VehicleWriteSerializer(Serializer):
    nopol: str
    merek: str
    jenis: str = ""
    tahun: int | None = None
    status: str = "siap_pakai"
    penanggung_jawab: str = ""
    no_chasis: str = ""
    no_mesin: str = ""
    group_kendaraan: str = "B"


class VehicleUpdateSerializer(Serializer):
    # No status: it is worked out from the inspections and repairs
    # (accounts.golongan.perbarui_status), so one sent along is ignored.
    nopol: str
    merek: str
    jenis: str = ""
    tahun: int | None = None
    penanggung_jawab: str = ""
    no_chasis: str = ""
    no_mesin: str = ""
    group_kendaraan: str | None = None  # left out: the vehicle's own


class VehicleSerializer(VehicleWriteSerializer):
    id: int = field(read_only=True)


class FleetSummaryResponse(Serializer):
    total: int
    ready: int
    in_repair: int
    due_soon: int


async def _save_vehicle(obj):
    # Django's save() only enforces DB-level constraints (uniqueness, CHECKs).
    # It never runs `choices=` (or other) field validation - that only happens
    # via full_clean(), which the HTML form calls implicitly through
    # form.is_valid(). Call it explicitly here so the API rejects the same
    # invalid input the form would. Django (as of this version) has no async
    # afull_clean(), so run the sync method off-thread via sync_to_async.
    #
    # validate_unique=False: skip nopol's uniqueness check here so a
    # duplicate nopol still falls through to asave() below and is reported
    # as 409 via the IntegrityError branch (the existing, more specific
    # contract), rather than as a generic 422 from this branch.
    try:
        await sync_to_async(obj.full_clean)(validate_unique=False)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.message_dict)
    try:
        await obj.asave()
    except IntegrityError as exc:
        if "nopol" in str(exc):
            raise HTTPException(status_code=409, detail="A vehicle with this nopol already exists")
        raise HTTPException(status_code=422, detail="Vehicle violates a database constraint")


@api.viewset("/api/vehicles")
class VehicleViewSet(ListMixin, RetrieveMixin, CreateMixin, UpdateMixin, DestroyMixin, ViewSet):
    queryset = Vehicle.objects.all()
    serializer_class = VehicleSerializer
    create_serializer_class = VehicleWriteSerializer
    update_serializer_class = VehicleUpdateSerializer
    auth = [access_auth]
    guards = [IsAuthenticated()]

    async def _hanya_superuser(self):
        # Like the Kendaraan menu: vehicles are listed, added, changed and
        # deleted by a superuser only (any other account would sidestep its
        # role's menus). Read from the database, not the token: the account
        # may have changed since the token was issued.
        from django.contrib.auth import get_user_model

        uid = extract_user_id_from_context(self.request)
        if not uid or not await get_user_model().objects.filter(pk=uid, is_active=True, is_superuser=True).aexists():
            raise HTTPException(status_code=403, detail="Superuser only")

    async def get_queryset(self):
        await self._hanya_superuser()
        return await super().get_queryset()

    async def perform_create(self, obj):
        await self._hanya_superuser()
        await _save_vehicle(obj)

    async def perform_update(self, obj):
        from accounts.golongan import punya_pemeriksaan  # accounts depends on fleet, not the other way round

        lama = await Vehicle.objects.values_list("group_kendaraan", flat=True).aget(pk=obj.pk)
        if obj.group_kendaraan is None:
            obj.group_kendaraan = lama
        # Locked once inspected, as in VehicleForm.
        if obj.group_kendaraan != lama and await sync_to_async(punya_pemeriksaan)(obj):
            raise HTTPException(status_code=409, detail="Group of a vehicle with inspections can't be changed")
        await _save_vehicle(obj)


@api.get("/api/fleet/summary", auth=[access_auth], guards=[IsAuthenticated()])
async def fleet_summary(request, x_real_ip: Annotated[str | None, Header(alias="x-real-ip")] = None) -> FleetSummaryResponse:
    from accounts.keamanan import tolak_bila_diblokir  # accounts depends on fleet, not the other way round

    await tolak_bila_diblokir(x_real_ip)
    return await sync_to_async(get_fleet_summary)()
