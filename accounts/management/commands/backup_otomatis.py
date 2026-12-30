"""Run Backup Otomatis (accounts.backup_otomatis) when it is due; with
--terus also record Analisis Armada's monthly vehicle status every hour
(accounts.analisis.catat_berkala) and clean up once a day (accounts.bersih).

    python manage.py backup_otomatis          # once: run if due, then stop
    python manage.py backup_otomatis --terus  # the penjadwal container: check every minute
"""
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from accounts import analisis, backup_otomatis, bersih
from accounts.models import BackupOtomatis

JEDA = 60  # seconds between two checks


class Command(BaseCommand):
    help = "Buat backup otomatis bila sudah waktunya (atau diminta lewat Jalankan Sekarang)."

    def add_arguments(self, parser):
        parser.add_argument("--terus", action="store_true", help="Terus berjalan, cek setiap menit (kontainer penjadwal).")

    def handle(self, *args, terus=False, verbosity=1, **options):
        if terus and verbosity:
            self.stdout.write("Penjadwal backup otomatis berjalan; cek setiap menit.")
        while True:
            try:
                close_old_connections()
                # The tab shows whether a scheduler is alive.
                BackupOtomatis.objects.filter(pk=backup_otomatis.pengaturan().pk).update(penjadwal_terakhir=timezone.now())
                riwayat = backup_otomatis.jalankan_bila_waktunya()
                if riwayat is not None and verbosity:
                    hasil = "berhasil" if riwayat.berhasil else "GAGAL"
                    self.stdout.write(f"Backup otomatis {hasil}: {riwayat.nama_berkas} {riwayat.pesan}")
            except Exception as galat:  # the database not up yet, say: try again next minute
                if not terus:
                    raise
                self.stderr.write(f"Penjadwal: {type(galat).__name__}: {galat}")
            if terus:
                # Analisis Armada's monthly status rows, every hour (accounts.analisis).
                try:
                    analisis.catat_berkala()
                except Exception as galat:
                    self.stderr.write(f"Penjadwal (status bulanan): {type(galat).__name__}: {galat}")
                try:
                    bersih.bersihkan_harian()
                except Exception as galat:
                    self.stderr.write(f"Penjadwal (pembersihan): {type(galat).__name__}: {galat}")
            if not terus:
                return
            time.sleep(JEDA)
