from django import forms
from django.db import transaction

from .images import compress_photo
from .models import Vehicle, VehiclePhoto

MIN_FOTO = 4
MAKS_FOTO = 4
# The sides the photos are of, in the order they are stored.
SISI_FOTO = ["Depan", "Belakang", "Kiri", "Kanan"]

TEXT_INPUT_CLASSES = (
    "w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm "
    "text-slate-900 shadow-sm placeholder:text-slate-400 focus:border-gold "
    "focus:outline-none focus:ring-2 focus:ring-gold/40 "
    "dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 "
    "dark:placeholder:text-slate-500"
)


FILE_INPUT_CLASSES = (
    "w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm "
    "text-slate-900 shadow-sm file:mr-3 file:rounded-md file:border-0 "
    "file:bg-green-600 file:px-3 file:py-1.5 file:text-sm file:font-medium "
    "file:text-white hover:file:bg-green-700 "
    "dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
)


class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleImageInput(attrs={"accept": "image/*"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        if not data:
            return []
        files = data if isinstance(data, (list, tuple)) else [data]
        return [super(MultipleImageField, self).clean(f, initial) for f in files]


def _kecilkan(upload):
    """compress_photo(), or a form error for a photo cut short on its way
    (Django's ImageField only looks at the start of the file)."""
    try:
        return compress_photo(upload)
    except (OSError, SyntaxError, ValueError):  # what Pillow raises on broken files
        raise forms.ValidationError(f"Foto {upload.name} rusak atau tidak bisa dibaca. Pilih foto lain.") from None


class VehicleForm(forms.ModelForm):
    # On create: MIN_FOTO to MAKS_FOTO photos (all named "foto"). On edit:
    # one input per side (foto_1..foto_4); a side left empty keeps its photo.
    foto = MultipleImageField(required=False, label="Foto Kendaraan")

    class Meta:
        model = Vehicle
        fields = ["nopol", "merek", "no_chasis", "no_mesin", "group_kendaraan", "jenis_ransus", "kepemilikan"]

    def __init__(self, *args, group_boleh=None, **kwargs):
        """``group_boleh``: the groups this user may add (Form Group), when adding."""
        super().__init__(*args, **kwargs)
        # Only RANUM has groups under it: any other vehicle stays in the group
        # the form was opened on, with nothing to pick.
        group = self.instance.group_kendaraan if self.instance.pk else self.initial.get("group_kendaraan", self.instance.group_kendaraan)
        self.pakai_group = group == Vehicle.GroupKendaraan.RANUM or group in Vehicle.ANAK_RANUM
        if self.pakai_group:
            grup = self.fields["group_kendaraan"]
            grup.label = "Group Kendaraan"
            grup.required = False  # left out: the one the form was opened on (clean_group_kendaraan)
            grup.choices = self._pilihan_group(group_boleh, group)
            # A group has its own inspection tables: a vehicle with inspections stays in it.
            self.group_terkunci = bool(self.instance.pk) and self._punya_pemeriksaan()
            grup.disabled = self.group_terkunci
        else:
            del self.fields["group_kendaraan"]
        self.pakai_jenis_ransus = group == Vehicle.GroupKendaraan.RANSUS
        if self.pakai_jenis_ransus:
            jenis = self.fields["jenis_ransus"]
            jenis.label = "Group Kendaraan"
            jenis.choices = [("", "— Pilih jenis RANSUS —"), *Vehicle.JenisRansus.choices]
            # A RANSUS vehicle from before stays editable without one.
            jenis.required = not self.instance.pk
            jenis.error_messages["required"] = "Pilih jenis RANSUS."
        else:
            del self.fields["jenis_ransus"]
        for name, field in self.fields.items():
            field.widget.attrs["class"] = FILE_INPUT_CLASSES if name == "foto" else TEXT_INPUT_CLASSES
        self.fields["nopol"].widget.attrs["placeholder"] = "B 9021 XY"
        self.fields["merek"].widget.attrs["placeholder"] = "TOYOTA HILUX"
        # Organik or Pinjaman has to be picked: a new vehicle starts on the
        # empty option, an existing one on what it has.
        self.fields["kepemilikan"].choices = [("", "— Pilih status —"), *Vehicle.Kepemilikan.choices]
        if not self.instance.pk:
            self.initial["kepemilikan"] = ""
        # Typed and stored in capitals (see _clean_kapital).
        for name in self.KAPITAL:
            self.fields[name].widget.attrs["class"] += " uppercase"

    def _pilihan_group(self, group_boleh, group):
        """RANUM's children. RANUM itself can't be picked: a vehicle stored as
        RANUM keeps it, and a form opened on the RANUM tab starts empty so that
        a child has to be chosen."""
        pilihan = [
            (kode.value, kode.label) for kode in Vehicle.ANAK_RANUM
            if group_boleh is None or kode in group_boleh
        ]
        if group == Vehicle.GroupKendaraan.RANUM:
            awal = ("ranum", "RANUM") if self.instance.pk else ("", "— Pilih jenis RANUM —")
            pilihan.insert(0, awal)
        return pilihan

    KAPITAL = ("nopol", "merek", "no_chasis", "no_mesin")

    def _clean_kapital(self, name):
        return (self.cleaned_data.get(name) or "").strip().upper()

    def clean_nopol(self):
        return self._clean_kapital("nopol")

    def clean_merek(self):
        return self._clean_kapital("merek")

    def clean_no_chasis(self):
        return self._clean_kapital("no_chasis")

    def clean_no_mesin(self):
        return self._clean_kapital("no_mesin")

    def sisi_foto(self):
        """Each side: its number (the foto_N input), label and current photo (or None)."""
        lama = list(self.instance.fotos.all()) if self.instance.pk else []
        return [
            {"nomor": i, "label": label, "foto": lama[i - 1] if i <= len(lama) else None}
            for i, label in enumerate(SISI_FOTO, 1)
        ]

    def _punya_pemeriksaan(self):
        from accounts.golongan import punya_pemeriksaan  # accounts depends on fleet, not the other way round

        return punya_pemeriksaan(self.instance)

    def clean_group_kendaraan(self):
        group = self.cleaned_data.get("group_kendaraan") or self.instance.group_kendaraan
        if group == Vehicle.GroupKendaraan.RANUM and not self.instance.pk:
            raise forms.ValidationError("Pilih jenis RANUM.")
        return group

    def clean_foto(self):
        files = self.cleaned_data["foto"]
        if self.instance.pk and not files:
            return files  # edit: the sides are checked in clean()
        if len(files) < MIN_FOTO:
            raise forms.ValidationError(f"Unggah minimal {MIN_FOTO} foto kendaraan (baru {len(files)}).")
        if len(files) > MAKS_FOTO:
            raise forms.ValidationError(f"Foto kendaraan maksimal {MAKS_FOTO} (terkirim {len(files)}).")
        return [_kecilkan(f) for f in files]

    def clean(self):
        cleaned = super().clean()
        self._foto_per_sisi = {}
        if self.instance.pk and not cleaned.get("foto"):
            lama = self.instance.fotos.count()
            for i, label in enumerate(SISI_FOTO, 1):
                f = self.files.get(f"foto_{i}")
                if f:
                    try:
                        self._foto_per_sisi[i] = _kecilkan(forms.ImageField().clean(f))
                    except forms.ValidationError as e:
                        self.add_error("foto", f"Foto {label}: {e.messages[0]}")
            # A side without a photo yet can't be left empty.
            kurang = [label for i, label in enumerate(SISI_FOTO, 1) if i > lama and i not in self._foto_per_sisi]
            if kurang:
                self.add_error("foto", f"Lengkapi foto: {', '.join(kurang)}.")
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        if commit and self.instance.pk:
            self._ikuti_yang_tersimpan()
        vehicle = super().save(commit=commit)
        if not commit:
            return vehicle
        lama = list(vehicle.fotos.all())
        diganti = []  # the files of replaced photos
        for i, f in sorted(self._foto_per_sisi.items()):
            foto = lama[i - 1] if i <= len(lama) else VehiclePhoto(vehicle=vehicle)
            if foto.pk:
                diganti.append(foto.image)
            foto.image = f
            foto.save()
        files = self.cleaned_data["foto"]
        if files:
            diganti += [foto.image for foto in lama]
            vehicle.fotos.all().delete()
            for f in files:
                VehiclePhoto.objects.create(vehicle=vehicle, image=f)
        # Only once the new ones are in: a save that fails keeps the old photos.
        transaction.on_commit(lambda: [image.delete(save=False) for image in diganti])
        return vehicle

    def _ikuti_yang_tersimpan(self):
        """Lock the vehicle's row and take over what may have changed since
        the form read it: its status (saving every column would put the old
        one back), and its group once an inspection was saved in it."""
        kini = Vehicle.objects.select_for_update().get(pk=self.instance.pk)
        self.instance.status = kini.status
        if self.instance.group_kendaraan != kini.group_kendaraan and self._punya_pemeriksaan():
            self.instance.group_kendaraan = kini.group_kendaraan
