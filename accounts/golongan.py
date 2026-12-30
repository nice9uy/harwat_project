"""Per-golongan wiring of the inspection and repair flows.

Each vehicle group has its own paper form, so its own inspection, item
and repair models; views look the group's entry up here instead of
hard-coding Golongan B.
"""
from dataclasses import dataclass, replace

from fleet.models import Vehicle

from . import pemeriksaan as checklist
from .forms import (
    PemeriksaanAmbulanForm,
    PemeriksaanBermotorForm,
    PemeriksaanEskavatorForm,
    PemeriksaanPemadamForm,
    PemeriksaanDieselForm,
    PemeriksaanGolonganBForm,
    PemeriksaanJeepDieselForm,
    PemeriksaanRansusForm,
    PemeriksaanRantisForm,
)
from .models import (
    PemeriksaanBermotor,
    PemeriksaanBermotorItem,
    PemeriksaanDiesel,
    PemeriksaanDieselItem,
    PemeriksaanJeepDiesel,
    PemeriksaanRansus,
    PemeriksaanRantis,
    PemeriksaanJeepDieselItem,
    PemeriksaanRansusItem,
    PemeriksaanRantisItem,
    PemeriksaanGolonganB,
    PemeriksaanGolonganBItem,
    PerbaikanBermotor,
    PerbaikanDiesel,
    PerbaikanJeepDiesel,
    PerbaikanRansus,
    PerbaikanRantis,
    PerbaikanGolonganB,
)


@dataclass(frozen=True)
class Golongan:
    form: type
    pemeriksaan_model: type
    item_model: type
    perbaikan_model: type
    relasi: str  # Vehicle related_name of the inspections
    kondisi: list
    pakai_jumlah: bool  # the paper form has a Jumlah column
    template: str  # checklist shown after the QR scan
    # Kondisi codes that need no repair: Baik, and Ada (the part is present).
    baik: tuple = ("B", "ADA")
    pakai_satuan: bool = False  # Sat / Jumlah Riil / Jumlah Nyata columns (diesel)
    # Chapters > systems > parts of the diesel-style checklists (their template).
    bab: tuple = ()
    # Part number -> (Sat, Jumlah Riil) printed on the paper form.
    bawaan: dict = None


GOLONGAN = {
    Vehicle.GroupKendaraan.GOLONGAN_B: Golongan(
        form=PemeriksaanGolonganBForm,
        pemeriksaan_model=PemeriksaanGolonganB,
        item_model=PemeriksaanGolonganBItem,
        perbaikan_model=PerbaikanGolonganB,
        relasi="pemeriksaan_golongan_b",
        kondisi=checklist.KONDISI,
        pakai_jumlah=True,
        template="accounts/_pemeriksaan_golongan_b.html",
    ),
    Vehicle.GroupKendaraan.KENDARAAN_BERMOTOR: Golongan(
        form=PemeriksaanBermotorForm,
        pemeriksaan_model=PemeriksaanBermotor,
        item_model=PemeriksaanBermotorItem,
        perbaikan_model=PerbaikanBermotor,
        relasi="pemeriksaan_bermotor",
        kondisi=checklist.KONDISI_BERMOTOR,
        pakai_jumlah=False,
        template="accounts/_pemeriksaan_bermotor.html",
    ),
    Vehicle.GroupKendaraan.KENDARAAN_DIESEL: Golongan(
        form=PemeriksaanDieselForm,
        pemeriksaan_model=PemeriksaanDiesel,
        item_model=PemeriksaanDieselItem,
        perbaikan_model=PerbaikanDiesel,
        relasi="pemeriksaan_diesel",
        kondisi=checklist.KONDISI_DIESEL,
        pakai_jumlah=False,
        template="accounts/_pemeriksaan_diesel.html",
        pakai_satuan=True,
        bab=tuple(checklist.DIESEL_BAB),
    ),
    Vehicle.GroupKendaraan.JEEP_DIESEL: Golongan(
        form=PemeriksaanJeepDieselForm,
        pemeriksaan_model=PemeriksaanJeepDiesel,
        item_model=PemeriksaanJeepDieselItem,
        perbaikan_model=PerbaikanJeepDiesel,
        relasi="pemeriksaan_jeep_diesel",
        kondisi=checklist.KONDISI_JEEP_DIESEL,
        pakai_jumlah=False,
        template="accounts/_pemeriksaan_diesel.html",
        pakai_satuan=True,
        bab=tuple(checklist.JEEP_DIESEL_BAB),
    ),
    Vehicle.GroupKendaraan.RANTIS: Golongan(
        form=PemeriksaanRantisForm,
        pemeriksaan_model=PemeriksaanRantis,
        item_model=PemeriksaanRantisItem,
        perbaikan_model=PerbaikanRantis,
        relasi="pemeriksaan_rantis",
        kondisi=checklist.KONDISI_RANTIS,
        pakai_jumlah=False,
        template="accounts/_pemeriksaan_diesel.html",
        pakai_satuan=True,
        bab=tuple(checklist.RANTIS_BAB),
    ),
    Vehicle.GroupKendaraan.RANSUS: Golongan(
        form=PemeriksaanRansusForm,
        pemeriksaan_model=PemeriksaanRansus,
        item_model=PemeriksaanRansusItem,
        perbaikan_model=PerbaikanRansus,
        relasi="pemeriksaan_ransus",
        kondisi=checklist.KONDISI_RANSUS,
        pakai_jumlah=False,
        template="accounts/_pemeriksaan_diesel.html",
        pakai_satuan=True,
        bab=tuple(checklist.RANSUS_BAB),
    ),
}


# A kind of a group with a paper form of its own: the group's tables, another
# equipment list. Keyed by its code, which the checklist URL takes too.
FORM_JENIS = {
    Vehicle.JenisRansus.AMBULAN: replace(
        GOLONGAN[Vehicle.GroupKendaraan.RANSUS],
        form=PemeriksaanAmbulanForm, bab=tuple(checklist.AMBULAN_BAB), bawaan=checklist.AMBULAN_BAWAAN,
    ),
    Vehicle.JenisRansus.ESKAVATOR: replace(
        GOLONGAN[Vehicle.GroupKendaraan.RANSUS],
        form=PemeriksaanEskavatorForm, bab=tuple(checklist.ESKAVATOR_BAB), bawaan=checklist.ESKAVATOR_BAWAAN,
    ),
    Vehicle.JenisRansus.PEMADAM: replace(
        GOLONGAN[Vehicle.GroupKendaraan.RANSUS],
        form=PemeriksaanPemadamForm, bab=tuple(checklist.PEMADAM_BAB), bawaan=checklist.PEMADAM_BAWAAN,
    ),
}


def kode_form(vehicle):
    """Code of the checklist a vehicle is inspected with: its kind's, else its group's."""
    if vehicle.group_kendaraan == Vehicle.GroupKendaraan.RANSUS and vehicle.jenis_ransus in FORM_JENIS:
        return vehicle.jenis_ransus
    return vehicle.group_kendaraan


def for_kode(kode):
    return GOLONGAN.get(kode) or FORM_JENIS.get(kode)


def for_vehicle(vehicle):
    return for_kode(kode_form(vehicle)) if vehicle is not None else None


def punya_pemeriksaan(vehicle):
    """Whether the vehicle was ever inspected. A group has its own inspection
    tables, so an inspected vehicle has to stay in its group."""
    return any(getattr(vehicle, cfg.relasi).exists() for cfg in GOLONGAN.values())


# The inspector's Kesimpulan is the vehicle's status on the dashboard cards.
STATUS_KESIMPULAN = {
    "siap_pakai": Vehicle.Status.SIAP_PAKAI,
    "perlu_perbaikan": Vehicle.Status.PERLU_SERVIS,  # card "Rusak Ringan"
    "tidak_layak_pakai": Vehicle.Status.DALAM_PERBAIKAN,  # card "Rusak Berat"
}


def status_kendaraan(vehicle, sebelum=None):
    """The vehicle's status from its latest inspection: what its Kesimpulan
    says (Siap Pakai -> Siap, Perlu Perbaikan -> Rusak Ringan, Tidak Layak
    Pakai -> Rusak Berat), with two corrections from the parts:

    * parts still not Baik under a Siap Pakai conclusion make it Rusak Ringan;
    * once every part that wasn't Baik has been repaired to Baik, it is Siap
      again: nothing is left to repair.

    Siap when never inspected. A vehicle declared Rusak / Tidak Layak Pakai
    (models.KendaraanRusak) is Rusak Berat, until an inspection made after
    the declaration: the newest of the two decides.

    ``sebelum``: the status as it was at that moment, from what was recorded
    up to then (Analisis Armada's past months).
    """
    def sampai(qs):
        return qs.filter(dibuat_pada__lte=sebelum) if sebelum is not None else qs

    cfg = for_vehicle(vehicle)
    terakhir = sampai(getattr(vehicle, cfg.relasi)).order_by("-dibuat_pada", "-id").first() if cfg else None
    dinyatakan = sampai(vehicle.rusak).order_by("-dibuat_pada", "-id").first()
    if dinyatakan is not None and (terakhir is None or terakhir.dibuat_pada <= dinyatakan.dibuat_pada):
        return Vehicle.Status.DALAM_PERBAIKAN
    if terakhir is None:
        return Vehicle.Status.SIAP_PAKAI
    awal = dict(terakhir.items.values_list("pk", "kondisi"))
    kini = dict(awal)
    # Oldest first, so each part ends on its latest repair.
    for item_id, kode in (
        sampai(cfg.perbaikan_model.objects.filter(item__pemeriksaan=terakhir))
        .order_by("dibuat_pada", "id").values_list("item_id", "kondisi")
    ):
        kini[item_id] = kode
    pernah_rusak = any(kode not in cfg.baik for kode in awal.values())
    masih_rusak = any(kode not in cfg.baik for kode in kini.values())
    if pernah_rusak and not masih_rusak:
        return Vehicle.Status.SIAP_PAKAI
    status = STATUS_KESIMPULAN.get(terakhir.kesimpulan, Vehicle.Status.SIAP_PAKAI)
    if masih_rusak and status == Vehicle.Status.SIAP_PAKAI:
        return Vehicle.Status.PERLU_SERVIS
    return status


def perbarui_status(vehicle):
    """Store status_kendaraan(); called whenever an inspection or a repair is saved.

    Worked out under the vehicle's row lock: an inspection and a repair saved
    at once would otherwise each work it out from what was there before the
    other, and the later write could leave the older answer. One after the
    other, the second sees everything committed before it. ``vehicle`` itself
    may have been read long before that, so the stored row is what counts."""
    from django.db import transaction

    with transaction.atomic():
        terkini = Vehicle.objects.select_for_update().filter(pk=vehicle.pk).first()
        if terkini is None:  # deleted meanwhile
            return vehicle.status
        status = status_kendaraan(terkini)
        if terkini.status != status:
            terkini.status = status
            terkini.save(update_fields=["status"])
    vehicle.status = status
    return status
