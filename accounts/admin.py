from django.contrib import admin
from django.db import transaction

from treebeard.admin import TreeAdmin
from treebeard.forms import movenodeform_factory

from fleet.models import Vehicle

from . import golongan
from .models import (
    AktivitasMencurigakan,
    LogError,
    KehadiranPengguna,
    BackupOtomatis,
    RiwayatBackupOtomatis,
    IpBlokir,
    Pemeliharaan,
    DraftPerbaikan,
    KendaraanRusak,
    BawahanPimpinan,
    AksesFormTambah,
    AkunPublik,
    Anggota,
    DraftPemeriksaan,
    GagalLogin,
    KmJadwal,
    StatusBulanan,
    Laporan,
    PekerjaanAktif,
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
    RevokedToken,
    Satuan,
    VpnPeer,
)


class StatusKendaraanMixin:
    """For what a vehicle's status is worked out from (golongan.status_kendaraan):
    changed or deleted here, the status follows as it does in the app."""

    jalur_kendaraan = "vehicle"  # from the model to its vehicle

    def _id_kendaraan(self, qs):
        return set(qs.order_by().values_list(self.jalur_kendaraan, flat=True))

    def _perbarui(self, ids):
        for vehicle in Vehicle.objects.filter(pk__in=ids).order_by("pk"):
            golongan.perbarui_status(vehicle)

    def save_model(self, request, obj, form, change):
        # The vehicle it was on, too: it may be moved to another.
        lama = self._id_kendaraan(self.model.objects.filter(pk=obj.pk)) if change else set()
        super().save_model(request, obj, form, change)
        self._perbarui(lama | self._id_kendaraan(self.model.objects.filter(pk=obj.pk)))

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        self._perbarui(self._id_kendaraan(self.model.objects.filter(pk=form.instance.pk)))

    def delete_model(self, request, obj):
        ids = self._id_kendaraan(self.model.objects.filter(pk=obj.pk))
        super().delete_model(request, obj)
        self._perbarui(ids)

    def delete_queryset(self, request, queryset):
        with transaction.atomic():
            ids = self._id_kendaraan(self.model.objects.filter(pk__in=list(queryset.values_list("pk", flat=True))))
            super().delete_queryset(request, queryset)
            self._perbarui(ids)


@admin.register(Laporan)
class LaporanAdmin(admin.ModelAdmin):
    list_display = ["nama", "nip", "pangkat", "jabatan", "satuan", "dibuat_pada"]
    list_filter = ["satuan"]
    search_fields = ["nama", "nip", "satuan__nama"]
    date_hierarchy = "dibuat_pada"
    list_select_related = ["satuan"]
    raw_id_fields = ["akun"]


@admin.register(RevokedToken)
class RevokedTokenAdmin(admin.ModelAdmin):
    list_display = ["jti", "revoked_at", "expires_at"]
    search_fields = ["jti"]


class PemeriksaanGolonganBItemInline(admin.TabularInline):
    model = PemeriksaanGolonganBItem
    extra = 0


@admin.register(PemeriksaanGolonganB)
class PemeriksaanGolonganBAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    list_display = [
        "vehicle", "pemeriksa", "pembagian_kelas", "eselon_reparasi",
        "macam_pemeriksaan", "buku_jalan", "kesatuan", "dibuat_pada",
    ]
    list_filter = ["macam_pemeriksaan", "pembagian_kelas", "eselon_reparasi", "buku_jalan"]
    list_select_related = ["vehicle", "pemeriksa", "kesatuan"]
    search_fields = ["vehicle__nopol", "pemeriksa__nama", "pemeriksa__nip", "kesatuan__nama"]
    date_hierarchy = "dibuat_pada"
    inlines = [PemeriksaanGolonganBItemInline]


@admin.register(PemeriksaanGolonganBItem)
class PemeriksaanGolonganBItemAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "pemeriksaan__vehicle"
    list_display = ["pemeriksaan", "nomor", "nama_alat", "jumlah", "kondisi", "keterangan"]
    list_filter = ["kondisi", "nama_alat"]
    list_select_related = ["pemeriksaan__vehicle"]
    search_fields = ["pemeriksaan__vehicle__nopol", "nama_alat", "keterangan"]


@admin.register(PerbaikanGolonganB)
class PerbaikanGolonganBAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "item__pemeriksaan__vehicle"
    list_display = ["item", "kendaraan", "kondisi", "jumlah", "teknisi", "dibuat_pada"]
    list_filter = ["kondisi"]
    list_select_related = ["item__pemeriksaan__vehicle", "teknisi"]
    search_fields = ["item__pemeriksaan__vehicle__nopol", "item__nama_alat", "teknisi__nama", "keterangan"]
    date_hierarchy = "dibuat_pada"

    @admin.display(description="Kendaraan", ordering="item__pemeriksaan__vehicle__nopol")
    def kendaraan(self, obj):
        return obj.item.pemeriksaan.vehicle


class PemeriksaanBermotorItemInline(admin.TabularInline):
    model = PemeriksaanBermotorItem
    extra = 0


@admin.register(PemeriksaanBermotor)
class PemeriksaanBermotorAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    list_display = [
        "vehicle", "pemeriksa", "bbm", "buku_harian", "macam_pemeriksaan", "tempat_pemeriksaan", "ukuran_ban", "dibuat_pada",
    ]
    list_filter = ["macam_pemeriksaan", "buku_harian"]
    list_select_related = ["vehicle", "pemeriksa"]
    search_fields = ["vehicle__nopol", "pemeriksa__nama", "pemeriksa__nip", "tempat_pemeriksaan"]
    date_hierarchy = "dibuat_pada"
    inlines = [PemeriksaanBermotorItemInline]


@admin.register(PemeriksaanBermotorItem)
class PemeriksaanBermotorItemAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "pemeriksaan__vehicle"
    list_display = ["pemeriksaan", "nomor", "nama_alat", "kondisi", "keterangan"]
    list_filter = ["kondisi", "nama_alat"]
    list_select_related = ["pemeriksaan__vehicle"]
    search_fields = ["pemeriksaan__vehicle__nopol", "nama_alat", "keterangan"]


@admin.register(PerbaikanBermotor)
class PerbaikanBermotorAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "item__pemeriksaan__vehicle"
    list_display = ["item", "kendaraan", "kondisi", "teknisi", "dibuat_pada"]
    list_filter = ["kondisi"]
    list_select_related = ["item__pemeriksaan__vehicle", "teknisi"]
    search_fields = ["item__pemeriksaan__vehicle__nopol", "item__nama_alat", "teknisi__nama", "keterangan"]
    date_hierarchy = "dibuat_pada"

    @admin.display(description="Kendaraan", ordering="item__pemeriksaan__vehicle__nopol")
    def kendaraan(self, obj):
        return obj.item.pemeriksaan.vehicle


@admin.register(Anggota)
class AnggotaAdmin(TreeAdmin):
    form = movenodeform_factory(Anggota)
    list_display = ["user", "admin"]
    list_select_related = ["user", "admin"]
    raw_id_fields = ["user", "admin"]


class PemeriksaanDieselItemInline(admin.TabularInline):
    model = PemeriksaanDieselItem
    extra = 0


@admin.register(PemeriksaanDiesel)
class PemeriksaanDieselAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    list_display = ["vehicle", "pemeriksa", "km_mil", "jam_mesin", "buku_pemeliharaan", "kondisi_ranmor", "dibuat_pada"]
    list_filter = ["macam_pemeriksaan", "kondisi_ranmor", "buku_pemeliharaan"]
    list_select_related = ["vehicle", "pemeriksa"]
    search_fields = ["vehicle__nopol", "pemeriksa__nama", "pemeriksa__nip"]
    date_hierarchy = "dibuat_pada"
    inlines = [PemeriksaanDieselItemInline]


@admin.register(PemeriksaanDieselItem)
class PemeriksaanDieselItemAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "pemeriksaan__vehicle"
    list_display = ["pemeriksaan", "nomor", "nama_alat", "satuan", "jumlah_riil", "jumlah_nyata", "kondisi", "keterangan"]
    list_filter = ["kondisi"]
    list_select_related = ["pemeriksaan__vehicle"]
    search_fields = ["pemeriksaan__vehicle__nopol", "nama_alat", "keterangan"]


@admin.register(PerbaikanDiesel)
class PerbaikanDieselAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "item__pemeriksaan__vehicle"
    list_display = ["item", "kendaraan", "kondisi", "teknisi", "dibuat_pada"]
    list_filter = ["kondisi"]
    list_select_related = ["item__pemeriksaan__vehicle", "teknisi"]
    search_fields = ["item__pemeriksaan__vehicle__nopol", "item__nama_alat", "teknisi__nama", "keterangan"]
    date_hierarchy = "dibuat_pada"

    @admin.display(description="Kendaraan", ordering="item__pemeriksaan__vehicle__nopol")
    def kendaraan(self, obj):
        return obj.item.pemeriksaan.vehicle


class PemeriksaanJeepDieselItemInline(admin.TabularInline):
    model = PemeriksaanJeepDieselItem
    extra = 0


@admin.register(PemeriksaanJeepDiesel)
class PemeriksaanJeepDieselAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    list_display = ["vehicle", "pemeriksa", "km_mil", "jam_mesin", "buku_pemeliharaan", "kondisi_ranmor", "dibuat_pada"]
    list_filter = ["macam_pemeriksaan", "kondisi_ranmor", "buku_pemeliharaan"]
    list_select_related = ["vehicle", "pemeriksa"]
    search_fields = ["vehicle__nopol", "pemeriksa__nama", "pemeriksa__nip"]
    date_hierarchy = "dibuat_pada"
    inlines = [PemeriksaanJeepDieselItemInline]


@admin.register(PemeriksaanJeepDieselItem)
class PemeriksaanJeepDieselItemAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "pemeriksaan__vehicle"
    list_display = ["pemeriksaan", "nomor", "nama_alat", "satuan", "jumlah_riil", "jumlah_nyata", "kondisi", "keterangan"]
    list_filter = ["kondisi"]
    list_select_related = ["pemeriksaan__vehicle"]
    search_fields = ["pemeriksaan__vehicle__nopol", "nama_alat", "keterangan"]


@admin.register(PerbaikanJeepDiesel)
class PerbaikanJeepDieselAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "item__pemeriksaan__vehicle"
    list_display = ["item", "kendaraan", "kondisi", "teknisi", "dibuat_pada"]
    list_filter = ["kondisi"]
    list_select_related = ["item__pemeriksaan__vehicle", "teknisi"]
    search_fields = ["item__pemeriksaan__vehicle__nopol", "item__nama_alat", "teknisi__nama", "keterangan"]
    date_hierarchy = "dibuat_pada"

    @admin.display(description="Kendaraan", ordering="item__pemeriksaan__vehicle__nopol")
    def kendaraan(self, obj):
        return obj.item.pemeriksaan.vehicle


class PemeriksaanRantisItemInline(admin.TabularInline):
    model = PemeriksaanRantisItem
    extra = 0


@admin.register(PemeriksaanRantis)
class PemeriksaanRantisAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    list_display = ["vehicle", "pemeriksa", "km_mil", "jam_mesin", "buku_pemeliharaan", "kondisi_ranmor", "dibuat_pada"]
    list_filter = ["macam_pemeriksaan", "kondisi_ranmor", "buku_pemeliharaan"]
    list_select_related = ["vehicle", "pemeriksa"]
    search_fields = ["vehicle__nopol", "pemeriksa__nama", "pemeriksa__nip"]
    date_hierarchy = "dibuat_pada"
    inlines = [PemeriksaanRantisItemInline]


@admin.register(PemeriksaanRantisItem)
class PemeriksaanRantisItemAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "pemeriksaan__vehicle"
    list_display = ["pemeriksaan", "nomor", "nama_alat", "satuan", "jumlah_riil", "jumlah_nyata", "kondisi", "keterangan"]
    list_filter = ["kondisi"]
    list_select_related = ["pemeriksaan__vehicle"]
    search_fields = ["pemeriksaan__vehicle__nopol", "nama_alat", "keterangan"]


@admin.register(PerbaikanRantis)
class PerbaikanRantisAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "item__pemeriksaan__vehicle"
    list_display = ["item", "kendaraan", "kondisi", "teknisi", "dibuat_pada"]
    list_filter = ["kondisi"]
    list_select_related = ["item__pemeriksaan__vehicle", "teknisi"]
    search_fields = ["item__pemeriksaan__vehicle__nopol", "item__nama_alat", "teknisi__nama", "keterangan"]
    date_hierarchy = "dibuat_pada"

    @admin.display(description="Kendaraan", ordering="item__pemeriksaan__vehicle__nopol")
    def kendaraan(self, obj):
        return obj.item.pemeriksaan.vehicle


class PemeriksaanRansusItemInline(admin.TabularInline):
    model = PemeriksaanRansusItem
    extra = 0


@admin.register(PemeriksaanRansus)
class PemeriksaanRansusAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    list_display = ["vehicle", "pemeriksa", "km_mil", "jam_mesin", "buku_pemeliharaan", "kondisi_ranmor", "dibuat_pada"]
    list_filter = ["macam_pemeriksaan", "kondisi_ranmor", "buku_pemeliharaan"]
    list_select_related = ["vehicle", "pemeriksa"]
    search_fields = ["vehicle__nopol", "pemeriksa__nama", "pemeriksa__nip"]
    date_hierarchy = "dibuat_pada"
    inlines = [PemeriksaanRansusItemInline]


@admin.register(PemeriksaanRansusItem)
class PemeriksaanRansusItemAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "pemeriksaan__vehicle"
    list_display = ["pemeriksaan", "nomor", "nama_alat", "satuan", "jumlah_riil", "jumlah_nyata", "kondisi", "keterangan"]
    list_filter = ["kondisi"]
    list_select_related = ["pemeriksaan__vehicle"]
    search_fields = ["pemeriksaan__vehicle__nopol", "nama_alat", "keterangan"]


@admin.register(PerbaikanRansus)
class PerbaikanRansusAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    jalur_kendaraan = "item__pemeriksaan__vehicle"
    list_display = ["item", "kendaraan", "kondisi", "teknisi", "dibuat_pada"]
    list_filter = ["kondisi"]
    list_select_related = ["item__pemeriksaan__vehicle", "teknisi"]
    search_fields = ["item__pemeriksaan__vehicle__nopol", "item__nama_alat", "teknisi__nama", "keterangan"]
    date_hierarchy = "dibuat_pada"

    @admin.display(description="Kendaraan", ordering="item__pemeriksaan__vehicle__nopol")
    def kendaraan(self, obj):
        return obj.item.pemeriksaan.vehicle


@admin.register(VpnPeer)
class VpnPeerAdmin(admin.ModelAdmin):
    list_display = ["user", "peer_name", "client_ip"]
    search_fields = ["user__username", "peer_name", "client_ip"]
    raw_id_fields = ["user"]


@admin.register(DraftPemeriksaan)
class DraftPemeriksaanAdmin(admin.ModelAdmin):
    list_display = ["vehicle", "pemeriksa", "diperbarui_pada"]
    search_fields = ["vehicle__nopol", "pemeriksa__username"]
    raw_id_fields = ["vehicle", "pemeriksa"]


@admin.register(Satuan)
class SatuanAdmin(admin.ModelAdmin):
    list_display = ["nama", "keterangan", "dibuat_pada", "matra"]
    list_filter = ["matra"]
    search_fields = ["nama", "keterangan"]


@admin.register(AkunPublik)
class AkunPublikAdmin(admin.ModelAdmin):
    list_display = ["user", "uuid", "matra"]
    search_fields = ["user__username", "uuid"]
    readonly_fields = ["uuid"]


@admin.register(AksesFormTambah)
class AksesFormTambahAdmin(admin.ModelAdmin):
    list_display = ["user", "form"]
    search_fields = ["user__username"]
    raw_id_fields = ["user"]


@admin.register(PekerjaanAktif)
class PekerjaanAktifAdmin(admin.ModelAdmin):
    list_display = ["user", "jenis", "vehicle", "keterangan", "dimulai_pada"]
    list_filter = ["jenis"]
    search_fields = ["user__username", "vehicle__nopol"]
    raw_id_fields = ["user", "vehicle"]


@admin.register(StatusBulanan)
class StatusBulananAdmin(admin.ModelAdmin):
    list_display = ["bulan", "vehicle", "status", "dicatat_pada"]
    list_filter = ["bulan", "status"]
    search_fields = ["vehicle__nopol"]
    raw_id_fields = ["vehicle"]


@admin.register(KmJadwal)
class KmJadwalAdmin(admin.ModelAdmin):
    list_display = ["komponen", "interval_km", "interval_bulan", "diperbarui_pada"]
    search_fields = ["komponen"]


@admin.register(BawahanPimpinan)
class BawahanPimpinanAdmin(admin.ModelAdmin):
    list_display = ["pimpinan", "ketua"]
    list_select_related = ["pimpinan", "ketua__user"]
    search_fields = ["pimpinan__username", "ketua__user__username"]
    raw_id_fields = ["pimpinan", "ketua"]


@admin.register(KendaraanRusak)
class KendaraanRusakAdmin(StatusKendaraanMixin, admin.ModelAdmin):
    list_display = ["vehicle", "pelapor", "alasan", "dibuat_pada"]
    list_select_related = ["vehicle", "pelapor"]
    search_fields = ["vehicle__nopol", "pelapor__nama", "alasan"]
    date_hierarchy = "dibuat_pada"
    raw_id_fields = ["vehicle", "pelapor"]


@admin.register(DraftPerbaikan)
class DraftPerbaikanAdmin(admin.ModelAdmin):
    list_display = ["vehicle", "teknisi", "diperbarui_pada"]
    search_fields = ["vehicle__nopol", "teknisi__username"]
    raw_id_fields = ["vehicle", "teknisi"]


@admin.register(GagalLogin)
class GagalLoginAdmin(admin.ModelAdmin):
    list_display = ["kunci", "jumlah", "sejak", "terkunci_sampai"]
    search_fields = ["kunci"]


@admin.register(AktivitasMencurigakan)
class AktivitasMencurigakanAdmin(admin.ModelAdmin):
    list_display = ["waktu", "ip", "jenis", "tingkat", "metode", "path", "user"]
    list_filter = ["jenis", "tingkat"]
    search_fields = ["ip", "path", "user_agent", "detail"]
    date_hierarchy = "waktu"


@admin.register(BackupOtomatis)
class BackupOtomatisAdmin(admin.ModelAdmin):
    list_display = ["aktif", "frekuensi", "jam", "tujuan", "berikutnya", "penjadwal_terakhir"]
    # The passwords are encrypted; they are set from the Backup Otomatis tab.
    readonly_fields = ["webdav_sandi", "s3_secret"]


@admin.register(RiwayatBackupOtomatis)
class RiwayatBackupOtomatisAdmin(admin.ModelAdmin):
    list_display = ["mulai", "selesai", "berhasil", "manual", "tujuan", "nama_berkas", "ukuran"]
    list_filter = ["berhasil", "tujuan"]
    search_fields = ["nama_berkas", "pesan"]


@admin.register(LogError)
class LogErrorAdmin(admin.ModelAdmin):
    list_display = ["waktu", "jenis", "pesan", "metode", "path", "ip", "user"]
    search_fields = ["jenis", "pesan", "path"]
    date_hierarchy = "waktu"
    raw_id_fields = ["user"]


@admin.register(KehadiranPengguna)
class KehadiranPenggunaAdmin(admin.ModelAdmin):
    list_display = ["user", "terakhir", "keluar"]
    search_fields = ["user__username"]
    raw_id_fields = ["user"]


@admin.register(IpBlokir)
class IpBlokirAdmin(admin.ModelAdmin):
    list_display = ["alamat", "alasan", "otomatis", "sampai", "dibuat_pada", "dibuat_oleh"]
    list_filter = ["otomatis"]
    search_fields = ["alamat", "alasan"]


@admin.register(Pemeliharaan)
class PemeliharaanAdmin(admin.ModelAdmin):
    list_display = ["aktif", "pesan", "perkiraan_selesai", "diubah_pada", "diubah_oleh"]
