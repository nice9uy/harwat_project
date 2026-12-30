"""Pengaturan > KM: the parts marked * on the inspection form and every how
many km each is due a check."""
import datetime

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from django.db.models import Max
from django.utils import timezone

from fleet.models import Servis, Vehicle

from . import golongan, pemeriksaan
from .forms import TEXT_INPUT_CLASSES
from .models import KmJadwal


def bertanda():
    """The parts marked * on the inspection forms: [(komponen, form, label)],
    the forms' own KM fields first, then Motor's parts in checklist order."""
    hasil = [
        (pemeriksaan.KM_GOLONGAN_B, "Golongan B", pemeriksaan.KM_GOLONGAN_B),
        # Keyed with their form: these share a name with another form's field.
        (f"{pemeriksaan.KM_GOLONGAN_B} (Motor)", "Motor", pemeriksaan.KM_GOLONGAN_B),
        (f"{pemeriksaan.KM_DIESEL} (Kendaraan Diesel)", "Kendaraan Diesel", pemeriksaan.KM_DIESEL),
        (f"{pemeriksaan.KM_DIESEL} (Jeep Diesel)", "Jeep Diesel", pemeriksaan.KM_DIESEL),
        (f"{pemeriksaan.KM_DIESEL} (RANTIS)", "RANTIS", pemeriksaan.KM_DIESEL),
        (f"{pemeriksaan.KM_DIESEL} (RANSUS)", "RANSUS", pemeriksaan.KM_DIESEL),
    ]
    hasil += [
        (nama, "Motor", f"{nomor}. {nama}")
        for nomor, nama in pemeriksaan.KOMPONEN_BERMOTOR_BERNOMOR if nama in pemeriksaan.KOMPONEN_BERMOTOR_KM
    ]
    return hasil


def daftar():
    """One row per marked part. Migrations make the rows; one missing (a part
    marked later) is made here."""
    tanda = bertanda()
    ada = {k.komponen: k for k in KmJadwal.objects.filter(komponen__in=[t[0] for t in tanda])}
    hasil = []
    for komponen, form, label in tanda:
        k = ada.get(komponen) or KmJadwal.objects.get_or_create(komponen=komponen)[0]
        k.form, k.label = form, label
        hasil.append(k)
    return hasil


class KmJadwalForm(forms.ModelForm):
    class Meta:
        model = KmJadwal
        fields = ["interval_km", "interval_bulan"]
        widgets = {
            "interval_km": forms.NumberInput(attrs={
                "class": TEXT_INPUT_CLASSES, "min": 1, "step": 500, "inputmode": "numeric", "placeholder": "5000",
            }),
            "interval_bulan": forms.NumberInput(attrs={
                "class": TEXT_INPUT_CLASSES, "min": 1, "max": 120, "inputmode": "numeric", "placeholder": "6",
            }),
        }


@login_required
def km_jadwal_edit(request, uid):
    """Set a marked part's km interval and Waktu Servis in the Pengaturan modal."""
    tanda = {komponen: (form, label) for komponen, form, label in bertanda()}
    obj = get_object_or_404(KmJadwal, uuid=uid, komponen__in=tanda)
    obj.form, obj.label = tanda[obj.komponen]
    if request.method == "POST":
        form = KmJadwalForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, f"Interval {obj.label} ({obj.form}) berhasil disimpan.")
            url = f"{reverse('accounts:pengaturan')}?tab=km"
            if request.headers.get("HX-Request") == "true":
                response = HttpResponse(status=204)
                response["HX-Redirect"] = url
                return response
            return redirect(url)
    else:
        form = KmJadwalForm(instance=obj)
    return render(request, "accounts/_km_jadwal_form.html", {"form": form, "obj": obj})


# Per vehicle group: its KmJadwal row (the form's own KM field, marked *) and
# the inspection column holding the odometer reading.
KM_GOLONGAN = {
    Vehicle.GroupKendaraan.GOLONGAN_B: (pemeriksaan.KM_GOLONGAN_B, "km_kendaraan"),
    Vehicle.GroupKendaraan.KENDARAAN_BERMOTOR: (f"{pemeriksaan.KM_GOLONGAN_B} (Motor)", "km_kendaraan"),
    Vehicle.GroupKendaraan.KENDARAAN_DIESEL: (f"{pemeriksaan.KM_DIESEL} (Kendaraan Diesel)", "km_mil"),
    Vehicle.GroupKendaraan.JEEP_DIESEL: (f"{pemeriksaan.KM_DIESEL} (Jeep Diesel)", "km_mil"),
    Vehicle.GroupKendaraan.RANTIS: (f"{pemeriksaan.KM_DIESEL} (RANTIS)", "km_mil"),
    Vehicle.GroupKendaraan.RANSUS: (f"{pemeriksaan.KM_DIESEL} (RANSUS)", "km_mil"),
}


def _bulan_antara(awal, akhir):
    """Whole months from ``awal`` to ``akhir`` (dates)."""
    bulan = (akhir.year - awal.year) * 12 + akhir.month - awal.month
    return bulan - 1 if akhir.day < awal.day else bulan


def _km_sejak(bacaan, terakhir):
    """Km driven since ``terakhir`` (a date; None: since new) from ``bacaan``,
    [(date, km)] oldest first. The reading at the service is the last one by
    then, or the first one after it when there was none yet."""
    kini = bacaan[-1][1]
    if terakhir is None:
        return kini
    sampai = [km for tanggal, km in bacaan if tanggal <= terakhir]
    sesudah = [km for tanggal, km in bacaan if tanggal > terakhir]
    if not sesudah:
        return 0
    awal = sampai[-1] if sampai else sesudah[0]
    # Below the reading at the service: the odometer was replaced (or that
    # reading mistyped), so count from the lowest one since.
    return kini - (awal if kini >= awal else min(sesudah))


def _lewat(aturan, terakhir, vehicle, bacaan):
    """Why ``vehicle`` is past a KmJadwal's intervals, its last service being on ``terakhir`` (or None)."""
    alasan = []
    if aturan is None:
        return alasan
    if aturan.interval_bulan:
        acuan = terakhir or (timezone.localtime(vehicle.dibuat_pada).date() if vehicle.dibuat_pada else None)
        bulan = _bulan_antara(acuan, timezone.localdate()) if acuan else 0
        if bulan >= aturan.interval_bulan:
            alasan.append(f"{bulan} bulan sejak {'servis terakhir' if terakhir else 'ditambahkan'}")
    if aturan.interval_km and bacaan:
        km = _km_sejak(bacaan, terakhir)
        if km >= aturan.interval_km:
            alasan.append(f"{km} km sejak {'servis terakhir' if terakhir else 'awal'}")
    return alasan


def _terbaru(*tanggal):
    return max((t for t in tanggal if t), default=None)


def perlu_servis(vehicles):
    """{vehicle pk: reason} for the vehicles due a service: those with parts
    still to repair (not Baik in the last inspection on their group's form and
    not repaired to Baik since), and those past the intervals of Pengaturan >
    KM for their group (a group with neither set is never due by them):

    * Waktu Servis: that many months since the last service (a Servis record
      or a repair), or since the vehicle was added when it never had one;
    * Interval KM: the odometer (read at the inspections and services) went up that many km
      since the last service (_km_sejak), or since new when it never had one.

    Motor's oil parts have intervals of their own, counted from the last
    Servis record or repair of that very part.
    """
    vehicles = list(vehicles)
    aturan = {k.komponen: k for k in KmJadwal.objects.all()}
    group = {v.pk: v.group_kendaraan for v in vehicles}
    ids = list(group)
    # A service dated ahead has not been done yet.
    servis = dict(
        Servis.objects.filter(vehicle__in=ids, tanggal__lte=timezone.localdate())
        .values_list("vehicle").annotate(t=Max("tanggal"))
    )
    perbaikan = {}  # vehicle pk -> date of its last repair
    bacaan = {}  # vehicle pk -> [(date, km)], oldest first
    belum = {}  # vehicle pk -> parts still to repair
    for kode, cfg in golongan.GOLONGAN.items():
        kolom = KM_GOLONGAN[kode][1]
        # vehicle pk -> its newest inspection's pk. On its present group's form
        # only: no page lists the parts of a former group's to repair them.
        terakhir_periksa = {}
        for vid, pk in (
            cfg.pemeriksaan_model.objects.filter(vehicle__in=[vid for vid, g in group.items() if g == kode])
            .order_by("dibuat_pada", "id").values_list("vehicle_id", "pk")
        ):
            terakhir_periksa[vid] = pk
        if terakhir_periksa:
            kendaraan_dari = {pk: vid for vid, pk in terakhir_periksa.items()}
            rusak = {  # part pk -> its inspection's pk, for the parts found not Baik
                pk: periksa for pk, periksa in cfg.item_model.objects.filter(pemeriksaan__in=list(kendaraan_dari))
                .exclude(kondisi__in=cfg.baik).values_list("pk", "pemeriksaan_id")
            }
            kini = {}  # part pk -> the condition its newest repair left it in
            for item_id, kondisi in (
                cfg.perbaikan_model.objects.filter(item__in=list(rusak)).order_by("dibuat_pada", "id").values_list("item_id", "kondisi")
            ):
                kini[item_id] = kondisi
            for pk, periksa in rusak.items():
                if kini.get(pk) not in cfg.baik:
                    vid = kendaraan_dari[periksa]
                    belum[vid] = belum.get(vid, 0) + 1
        for vid, waktu in (
            cfg.perbaikan_model.objects.filter(item__pemeriksaan__vehicle__in=ids)
            .values_list("item__pemeriksaan__vehicle").annotate(t=Max("dibuat_pada"))
        ):
            perbaikan[vid] = _terbaru(perbaikan.get(vid), timezone.localtime(waktu).date())
        for vid, waktu, km in (
            cfg.pemeriksaan_model.objects.filter(vehicle__in=ids).exclude(**{kolom: None})
            .values_list("vehicle_id", "dibuat_pada", kolom)
        ):
            bacaan.setdefault(vid, []).append((waktu, km))
    for vid, tanggal, km in (
        Servis.objects.filter(vehicle__in=ids, tanggal__lte=timezone.localdate()).exclude(km=None)
        .values_list("vehicle_id", "tanggal", "km")
    ):
        # The last reading of its day: the count starts from it.
        akhir_hari = timezone.make_aware(datetime.datetime.combine(tanggal, datetime.time.max))
        bacaan.setdefault(vid, []).append((akhir_hari, km))
    # Sorted here: a vehicle that changed group has readings on two forms.
    bacaan = {vid: [(timezone.localtime(w).date(), km) for w, km in sorted(b)] for vid, b in bacaan.items()}

    motor = Vehicle.GroupKendaraan.KENDARAAN_BERMOTOR
    oli = [
        aturan[nama] for _, nama in pemeriksaan.KOMPONEN_BERMOTOR_BERNOMOR
        if nama in pemeriksaan.KOMPONEN_BERMOTOR_KM and nama in aturan
        and (aturan[nama].interval_km or aturan[nama].interval_bulan)
    ]
    perbaikan_oli = {}  # (vehicle pk, part) -> date of its last repair
    if oli:
        for vid, nama, waktu in (
            golongan.GOLONGAN[motor].perbaikan_model.objects
            .filter(item__pemeriksaan__vehicle__in=ids, item__nama_alat__in=[a.komponen for a in oli])
            .values_list("item__pemeriksaan__vehicle", "item__nama_alat").annotate(t=Max("dibuat_pada"))
        ):
            perbaikan_oli[vid, nama] = timezone.localtime(waktu).date()

    hasil = {}
    for v in vehicles:
        alasan = [f"{belum[v.pk]} komponen belum diperbaiki"] if belum.get(v.pk) else []
        km = bacaan.get(v.pk)
        umum = aturan.get(KM_GOLONGAN.get(v.group_kendaraan, ("",))[0])
        alasan += _lewat(umum, _terbaru(servis.get(v.pk), perbaikan.get(v.pk)), v, km)
        if v.group_kendaraan == motor:
            for a in oli:
                terakhir = _terbaru(servis.get(v.pk), perbaikan_oli.get((v.pk, a.komponen)))
                alasan += [f"{a.komponen}: {teks}" for teks in _lewat(a, terakhir, v, km)]
        if alasan:
            hasil[v.pk] = " · ".join(alasan)
    return hasil
