import csv
from pathlib import Path

from django.core.management.base import BaseCommand

from accounts.models import Satuan

BERKAS = Path(__file__).resolve().parents[2] / "data" / "satuan_tni_ad.csv"


class Command(BaseCommand):
    help = (
        "Isi Pengaturan > Satuan dengan Kodam, Korem, Kodim dan Koramil dari "
        "accounts/data/satuan_tni_ad.csv. Aman diulang: satuan yang namanya sudah ada dilewati."
    )

    def add_arguments(self, parser):
        parser.add_argument("berkas", nargs="?", default=str(BERKAS), help="CSV berkolom jenis,nama,keterangan")
        parser.add_argument(
            "--bila-kosong", action="store_true",
            help="Hanya bila belum ada satuan sama sekali (prod.sh): satuan yang diganti nama atau dihapus tidak kembali.",
        )

    def handle(self, *args, **options):
        if options["bila_kosong"] and Satuan.objects.exists():
            self.stdout.write("Satuan sudah terisi, tidak diubah.")
            return
        with open(options["berkas"], newline="") as f:
            baris = list(csv.DictReader(f))
        ada = {Satuan.kunci(nama) for nama in Satuan.objects.values_list("nama", flat=True)}
        baru = [
            Satuan(nama=b["nama"].strip(), keterangan=b.get("keterangan", "").strip())
            for b in baris if b["nama"].strip() and Satuan.kunci(b["nama"]) not in ada
        ]
        Satuan.objects.bulk_create(baru, batch_size=500)
        per_jenis = {}
        for b in baris:
            per_jenis[b["jenis"]] = per_jenis.get(b["jenis"], 0) + 1
        rincian = ", ".join(f"{n} {j.title()}" for j, n in per_jenis.items())
        self.stdout.write(f"{len(baru)} satuan ditambahkan, {len(baris) - len(baru)} sudah ada ({rincian} di berkas).")
