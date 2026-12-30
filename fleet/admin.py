from django.contrib import admin
from django.db import transaction

from .models import Jadwal, NonKendaraan, Servis, Vehicle, VehiclePhoto


class VehiclePhotoInline(admin.TabularInline):
    model = VehiclePhoto
    extra = 0


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ["nopol", "group_kendaraan", "merek", "no_chasis", "no_mesin", "kepemilikan", "matra", "status"]
    list_filter = ["group_kendaraan", "jenis_ransus", "matra", "kepemilikan", "status", "jenis"]
    search_fields = ["nopol", "merek", "no_chasis", "no_mesin"]
    raw_id_fields = ["ditambahkan_oleh", "penambah"]
    inlines = [VehiclePhotoInline]

    def get_readonly_fields(self, request, obj=None):
        from accounts.golongan import punya_pemeriksaan  # accounts depends on fleet, not the other way round

        # The status is worked out from the inspections and repairs; the group
        # is locked once inspected, as in VehicleForm.
        kunci = ["group_kendaraan"] if obj is not None and punya_pemeriksaan(obj) else []
        return ["status", *kunci]

    def save_model(self, request, obj, form, change):
        from accounts.golongan import perbarui_status, punya_pemeriksaan

        with transaction.atomic():
            if change:
                # Saving writes every column: under the row lock, what an
                # inspection saved meanwhile is taken over, not put back.
                kini = Vehicle.objects.select_for_update().get(pk=obj.pk)
                obj.status = kini.status
                if punya_pemeriksaan(kini):
                    obj.group_kendaraan = kini.group_kendaraan
            super().save_model(request, obj, form, change)
            perbarui_status(obj)


@admin.register(VehiclePhoto)
class VehiclePhotoAdmin(admin.ModelAdmin):
    list_display = ["id", "vehicle", "image"]
    list_select_related = ["vehicle"]
    search_fields = ["vehicle__nopol"]


@admin.register(Jadwal)
class JadwalAdmin(admin.ModelAdmin):
    list_display = ["tanggal", "vehicle", "kegiatan", "status", "keterangan"]
    list_filter = ["kegiatan", "status"]
    list_select_related = ["vehicle"]
    search_fields = ["vehicle__nopol", "keterangan"]
    date_hierarchy = "tanggal"


@admin.register(Servis)
class ServisAdmin(admin.ModelAdmin):
    list_display = ["tanggal", "vehicle", "jenis_servis", "km", "bengkel", "biaya", "dicatat_oleh"]
    list_select_related = ["vehicle", "dicatat_oleh"]
    search_fields = ["vehicle__nopol", "jenis_servis", "bengkel", "keterangan"]
    date_hierarchy = "tanggal"


@admin.register(NonKendaraan)
class NonKendaraanAdmin(admin.ModelAdmin):
    list_display = ["kode_barang", "group", "nama_barang", "merek", "no_seri", "jumlah", "satuan", "kondisi"]
    list_filter = ["group", "kondisi"]
    search_fields = ["kode_barang", "nama_barang", "merek", "no_seri"]
    raw_id_fields = ["ditambahkan_oleh"]
