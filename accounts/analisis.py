"""Analisis Armada: two tabs for the Admins, the Pimpinan and the superuser.

* Tren Kesiapan: how many vehicles were Siap, Rusak Ringan and Rusak Berat
  each month, and the share that was Siap, overall and per Satuan. A past
  month is read from models.StatusBulanan (the status each vehicle ended the
  month on, recorded every hour by catat_berkala); this month is the
  vehicles' status now.
* Komponen Sering Rusak: the parts inspections found Rusak Ringan or Rusak
  Berat most often in a period, and which Merk/Type is damaged most.

Both are narrowed like the dashboard (dashboard.cakupan) and filtered by
vehicle group and Satuan (of whoever added the vehicle).
"""
import datetime

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone

from fleet.models import Vehicle

from . import golongan
from .models import StatusBulanan

BULAN_TREN = 12
SIAP, RINGAN, BERAT = Vehicle.Status.SIAP_PAKAI, Vehicle.Status.PERLU_SERVIS, Vehicle.Status.DALAM_PERBAIKAN
KUNCI_STATUS = {SIAP: "siap", RINGAN: "ringan", BERAT: "berat"}
RUSAK = ("RR", "RB")
TANPA_SATUAN = "Tanpa satuan"
NAMA_BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def geser_bulan(bulan, n):
    """The first day of the month ``n`` months from ``bulan`` (a first day)."""
    i = bulan.month - 1 + n
    return datetime.date(bulan.year + i // 12, i % 12 + 1, 1)


def _bulan_ini():
    return timezone.localdate().replace(day=1)


def _akhir(bulan):
    """The last moment of the month ``bulan``."""
    awal_berikut = timezone.make_aware(datetime.datetime.combine(geser_bulan(bulan, 1), datetime.time.min))
    return awal_berikut - datetime.timedelta(microseconds=1)


def _persen(n, total):
    return round(n * 100 / total, 1) if total else None


# --- Recording the months -------------------------------------------------------

def catat_bulan_ini():
    """Every vehicle's status now as this month's row (made or updated)."""
    sekarang = timezone.now()  # read once: a record running over midnight stays in its own month
    bulan = timezone.localdate(sekarang).replace(day=1)
    StatusBulanan.objects.bulk_create(
        [StatusBulanan(vehicle_id=pk, bulan=bulan, status=status, dicatat_pada=sekarang)
         for pk, status in Vehicle.objects.values_list("pk", "status")],
        batch_size=1000, update_conflicts=True, unique_fields=["vehicle", "bulan"], update_fields=["status", "dicatat_pada"],
    )


def lengkapi(bulan=BULAN_TREN):
    """Close each of the last ``bulan`` months before this one, one time:
    worked out from the inspection history (golongan.status_kendaraan as it
    was at the month's end), for the vehicles there were by then. Rows made
    during the month are only its last hourly record, which misses what came
    after it, so they are replaced. A row recorded after the month's end
    means it is closed (all its rows are written in one transaction)."""
    ini, sekarang = _bulan_ini(), timezone.now()
    for i in range(bulan - 1, 0, -1):
        b = geser_bulan(ini, -i)
        akhir = _akhir(b)
        if StatusBulanan.objects.filter(bulan=b, dicatat_pada__gt=akhir).exists():
            continue
        ada = Vehicle.objects.filter(Q(dibuat_pada__lte=akhir) | Q(dibuat_pada__isnull=True))
        StatusBulanan.objects.bulk_create(
            [StatusBulanan(vehicle=v, bulan=b, status=golongan.status_kendaraan(v, sebelum=akhir), dicatat_pada=sekarang)
             for v in ada.iterator()],
            batch_size=1000, update_conflicts=True, unique_fields=["vehicle", "bulan"], update_fields=["status", "dicatat_pada"],
        )


_lengkap_hari = None  # the day lengkapi last ran in this process
_jam_dicatat = None  # the hour this month was last recorded
_coba_lagi = None  # after a failure: not before this
JEDA_GAGAL = datetime.timedelta(minutes=30)


def catat_berkala(sekarang=None):
    """Called every minute by the penjadwal container: close the months
    that are over once a day (heavy the first time), and record this month
    once an hour.
    After a failure, waits JEDA_GAGAL before trying again."""
    global _lengkap_hari, _jam_dicatat, _coba_lagi
    sekarang = timezone.localtime(sekarang or timezone.now())
    if _coba_lagi is not None and sekarang < _coba_lagi:
        return
    try:
        if _lengkap_hari != sekarang.date():
            lengkapi()
            _lengkap_hari = sekarang.date()
        jam = sekarang.replace(minute=0, second=0, microsecond=0)
        if _jam_dicatat != jam:
            catat_bulan_ini()
            _jam_dicatat = jam
        _coba_lagi = None
    except Exception:
        _coba_lagi = sekarang + JEDA_GAGAL
        raise


# --- Tren Kesiapan --------------------------------------------------------------

def _kendaraan(users, golongan_kode="", satuan=None, merek=""):
    from .dashboard import _kendaraan as dalam_cakupan

    qs = dalam_cakupan(users)
    if golongan_kode:
        qs = qs.filter(group_kendaraan=golongan_kode)
    if satuan:
        qs = qs.filter(penambah__satuan=satuan)
    if merek:
        qs = qs.filter(merek__icontains=merek)
    return qs


def tren(users, bulan=BULAN_TREN, golongan_kode="", satuan=None):
    """{"bulan": [{bulan, label, siap, ringan, berat, total, persen}, ...] oldest
    first, "satuan": [{nama, total, siap, persen, persen_lalu, selisih}, ...]
    least ready first}."""
    ini = _bulan_ini()
    daftar = [geser_bulan(ini, -i) for i in range(bulan - 1, -1, -1)]
    kendaraan = _kendaraan(users, golongan_kode, satuan)
    hitung = {}  # (month, unit) -> {"siap": n, ...}

    def tambah(b, nama, status, n):
        sel = hitung.setdefault((b, nama or TANPA_SATUAN), {"siap": 0, "ringan": 0, "berat": 0})
        if status in KUNCI_STATUS:
            sel[KUNCI_STATUS[status]] += n

    lalu = (
        StatusBulanan.objects.filter(vehicle__in=kendaraan, bulan__gte=daftar[0], bulan__lt=ini).order_by()
        .values_list("bulan", "vehicle__penambah__satuan__nama", "status").annotate(n=Count("id"))
    )
    for b, nama, status, n in lalu:
        tambah(b, nama, status, n)
    for nama, status, n in kendaraan.order_by().values_list("penambah__satuan__nama", "status").annotate(n=Count("id")):
        tambah(ini, nama, status, n)

    hasil_bulan = []
    for b in daftar:
        jumlah = {"siap": 0, "ringan": 0, "berat": 0}
        for (bb, _), sel in hitung.items():
            if bb == b:
                for k in jumlah:
                    jumlah[k] += sel[k]
        total = sum(jumlah.values())
        hasil_bulan.append({
            "bulan": b, "label": f"{NAMA_BULAN[b.month - 1]} {b.year % 100:02d}", **jumlah, "total": total,
            "persen": _persen(jumlah["siap"], total),
        })

    sebelum = geser_bulan(ini, -1)
    per_satuan = []
    for nama in sorted({nama for (b, nama) in hitung if b == ini}):
        kini = hitung[(ini, nama)]
        total = sum(kini.values())
        dulu = hitung.get((sebelum, nama))
        persen = _persen(kini["siap"], total)
        persen_lalu = _persen(dulu["siap"], sum(dulu.values())) if dulu else None
        per_satuan.append({
            "nama": nama, "total": total, **kini, "persen": persen, "persen_lalu": persen_lalu,
            "selisih": round(persen - persen_lalu, 1) if persen is not None and persen_lalu is not None else None,
        })
    per_satuan.sort(key=lambda s: (s["persen"] if s["persen"] is not None else 101, s["nama"]))
    return {"bulan": hasil_bulan, "satuan": per_satuan}


# --- Komponen Sering Rusak ------------------------------------------------------

def komponen(users, dari=None, sampai=None, golongan_kode="", satuan=None, merek=""):
    """{"komponen": [{nama, kendaraan, temuan, rb, rr, persen_kumulatif}, ...],
    "merek": [{merek, kendaraan, kendaraan_rusak, temuan, persen}, ...]}: the
    inspection findings Rusak Ringan / Rusak Berat between ``dari`` and
    ``sampai`` (dates, either may be None). A part is ranked by how many
    vehicles had it damaged, then by how often it was found so."""
    kendaraan = _kendaraan(users, golongan_kode, satuan, merek)
    per_komponen, per_merek = {}, {}
    for kode, cfg in golongan.GOLONGAN.items():
        if golongan_kode and kode != golongan_kode:
            continue
        items = cfg.item_model.objects.filter(kondisi__in=RUSAK, pemeriksaan__vehicle__in=kendaraan)
        if dari:
            items = items.filter(pemeriksaan__dibuat_pada__date__gte=dari)
        if sampai:
            items = items.filter(pemeriksaan__dibuat_pada__date__lte=sampai)
        # The vehicles are gathered as sets: one can be here twice, on the
        # forms of two groups or with a part written two ways.
        for nama, vid, merk, rb, rr in (
            items.order_by().values_list("nama_alat", "pemeriksaan__vehicle", "pemeriksaan__vehicle__merek")
            .annotate(rb=Count("id", filter=Q(kondisi="RB")), rr=Count("id", filter=Q(kondisi="RR")))
        ):
            nama, merk = nama.strip(), merk.strip()
            k = per_komponen.setdefault(nama.casefold(), {"nama": nama, "kendaraan": set(), "temuan": 0, "rb": 0, "rr": 0})
            k["kendaraan"].add(vid)
            k["temuan"] += rb + rr
            k["rb"] += rb
            k["rr"] += rr
            m = per_merek.setdefault(merk.casefold(), {"merek": merk, "kendaraan_rusak": set(), "temuan": 0, "kendaraan": 0})
            m["kendaraan_rusak"].add(vid)
            m["temuan"] += rb + rr
    for k in per_komponen.values():
        k["kendaraan"] = len(k["kendaraan"])
    for m in per_merek.values():
        m["kendaraan_rusak"] = len(m["kendaraan_rusak"])

    daftar = sorted(per_komponen.values(), key=lambda k: (-k["kendaraan"], -k["temuan"], k["nama"].casefold()))
    semua, jalan = sum(k["temuan"] for k in daftar), 0
    for k in daftar:
        jalan += k["temuan"]
        k["persen_kumulatif"] = _persen(jalan, semua)

    for merk, n in kendaraan.order_by().values_list("merek").annotate(n=Count("id")):
        m = per_merek.get(merk.strip().casefold())
        if m is not None:
            m["kendaraan"] += n
    for m in per_merek.values():
        m["persen"] = _persen(m["kendaraan_rusak"], m["kendaraan"])
    merek_urut = sorted(per_merek.values(), key=lambda m: (-(m["persen"] or 0), -m["temuan"], m["merek"].casefold()))
    return {"komponen": daftar, "merek": merek_urut}


# --- The page -------------------------------------------------------------------

TAB = [("kesiapan", "Tren Kesiapan"), ("komponen", "Komponen Sering Rusak")]
HEADER_KOMPONEN = ["Sparepart / Komponen", "Kendaraan Terdampak", "Jumlah Temuan", "Rusak Berat", "Rusak Ringan", "% Kumulatif Temuan"]


def _grafik(data):
    from .dashboard import _bilangan, _kolom

    label = [m["label"] for m in data["bulan"]]
    return {
        "status": _kolom(label, [
            ("Siap", "seri-1", [m["siap"] for m in data["bulan"]]),
            ("Rusak Ringan", "seri-2", [m["ringan"] for m in data["bulan"]]),
            ("Rusak Berat", "seri-3", [m["berat"] for m in data["bulan"]]),
        ]),
        "persen": _kolom(
            label, [("% Siap", "seri-1", [m["persen"] for m in data["bulan"]])],
            format_nilai=lambda v: f"{_bilangan(v)}%", minimum=100,
        ),
    }


@login_required
def analisis_view(request):
    """Analisis Armada (?tab=kesiapan|komponen); the part list also as Excel (?unduh=excel)."""
    from . import dashboard, laporan

    f = laporan._filter(request)
    # Opened without a Satuan choice, the page starts on the unit the user's
    # account belongs to (AkunPublik.satuan, picked in Tambah User / Edit).
    # Emptied and applied (?satuan=), it shows every unit.
    satuan_saya = getattr(getattr(request.user, "publik", None), "satuan", None)
    if "satuan" not in request.GET and satuan_saya is not None:
        f["satuan"] = satuan_saya
    pilihan = laporan._pilihan_satuan()
    # The options are the units someone's biodata names; the user's own is
    # added so that it shows in the field even before anyone of it reported.
    if satuan_saya is not None and satuan_saya not in pilihan:
        pilihan = sorted([*pilihan, satuan_saya], key=lambda s: s.nama)
    tab = "komponen" if request.GET.get("tab") == "komponen" else "kesiapan"
    users = dashboard.cakupan(request.user)
    konteks = {
        "tab": tab, "tab_pilihan": TAB, "f": f, "golongan_pilihan": Vehicle.GroupKendaraan.choices,
        "satuan_opsi": laporan.opsi_satuan(pilihan),
    }
    if tab == "kesiapan":
        data = tren(users, golongan_kode=f["golongan"], satuan=f["satuan"])
        konteks.update(data=data, grafik=_grafik(data), kini=data["bulan"][-1], lalu=data["bulan"][-2])
        return render(request, "accounts/analisis.html", konteks)

    # The part list covers the last 12 months unless a period is picked.
    if "dari" not in request.GET and "sampai" not in request.GET:
        f["dari"] = timezone.localdate() - datetime.timedelta(days=365)
    merek = request.GET.get("merek", "").strip()
    data = komponen(users, f["dari"], f["sampai"], f["golongan"], f["satuan"], merek)
    if request.GET.get("unduh") == "excel":
        rows = [(k["nama"], k["kendaraan"], k["temuan"], k["rb"], k["rr"], f"{k['persen_kumulatif']}%") for k in data["komponen"]]
        keterangan = laporan._keterangan_filter(f) + (f' · Merk/Type "{merek}"' if merek else "")
        return laporan._excel("Komponen Sering Rusak", HEADER_KOMPONEN, rows, f, "komponen-sering-rusak.xlsx", keterangan)
    teratas = max((k["kendaraan"] for k in data["komponen"]), default=0)
    for k in data["komponen"]:
        k["lebar"] = round(k["kendaraan"] * 100 / teratas) if teratas else 0
    konteks.update(data=data, merek=merek, query=request.GET.urlencode())
    return render(request, "accounts/analisis.html", konteks)
