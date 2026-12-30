"""Brings every Tim member's Satuan and matra onto their Ketua Tim's, and a Ketua Tim's
biodata onto their account's (accounts/satuan_tim.py), for the data from before the rule. Shows what would change unless --terapkan.

    python manage.py samakan_satuan_tim              # what would change
    python manage.py samakan_satuan_tim --terapkan   # change it
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from accounts import roles, satuan_tim
from accounts.models import AkunPublik, Anggota, Laporan, Satuan


class Command(BaseCommand):
    help = "Samakan satuan dan matra anggota tim dengan satuan Ketua Tim-nya."

    def add_arguments(self, parser):
        parser.add_argument("--terapkan", action="store_true", help="benar-benar ubah (tanpa ini: hanya tampilkan)")

    def handle(self, terapkan=False, **options):
        nama = dict(Satuan.objects.values_list("pk", "nama"))
        label_matra = dict(roles.MATRA)
        beda = beda_matra = 0
        for ketua in Anggota.objects.filter(depth=1).select_related("user"):
            if matra := satuan_tim.matra_ketua(ketua):
                for anggota in ketua.get_children().exclude(user__publik__matra=matra).select_related("user__publik"):
                    beda_matra += 1
                    self.stdout.write(
                        f"  {anggota.user.username}: {label_matra.get(anggota.user.publik.matra, 'tanpa matra')}"
                        f" -> {label_matra[matra]} (Ketua Tim {ketua.user.username})"
                    )
            satuan = satuan_tim.satuan_ketua(ketua.user)
            if not satuan:
                self.stdout.write(f"- Ketua Tim {ketua.user.username}: belum punya satuan, timnya dilewati")
                continue
            for anggota in (ketua, *ketua.get_children().select_related("user")):
                lama = set(Laporan.objects.filter(akun=anggota.user).values_list("satuan", flat=True))
                lama |= set(AkunPublik.objects.filter(user=anggota.user).exclude(satuan=None).values_list("satuan", flat=True))
                if lama and lama != {satuan}:
                    beda += 1
                    self.stdout.write(
                        f"  {anggota.user.username}: {', '.join(nama.get(s, '-') for s in sorted(lama))} -> {nama[satuan]}"
                        f" (Ketua Tim {ketua.user.username})"
                    )
        if not terapkan:
            self.stdout.write(f"{beda} akun akan dipindah satuannya, {beda_matra} matranya. Jalankan dengan --terapkan untuk mengubah.")
            return
        with transaction.atomic():
            semua = list(Anggota.objects.filter(depth=1).select_related("user"))
            diubah = sum(satuan_tim.samakan_tim(k.user) for k in semua)
            matra = sum(satuan_tim.samakan_matra_tim(k) for k in semua)
        self.stdout.write(
            f"Selesai: {diubah} data (akun dan biodata) dipindah ke satuan Ketua Tim, {matra} akun ke matranya."
        )
