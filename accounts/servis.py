"""Catat Servis: a service (oil change, tune-up, ...) recorded for a vehicle
of the dashboard's list. The vehicle's Perlu Servis count (km_jadwal) starts
again from it. Superuser, Admin and Ketua Tim, each for the vehicles their
dashboard shows; a wrong record is taken back in the Admin Panel."""
import datetime
import re

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from fleet.models import Servis, Vehicle

from . import dashboard, km_jadwal, roles
from .forms import TEXT_INPUT_CLASSES

# The same service again within this many seconds is the form sent twice.
KIRIM_GANDA_DETIK = 120
RIWAYAT_MAKS = 5


class AngkaField(forms.IntegerField):
    """A whole number that may be typed with dots between the thousands (12.500)."""

    widget = forms.TextInput

    def __init__(self, **kwargs):
        super().__init__(min_value=0, required=False, **kwargs)
        self.widget.attrs = {"class": TEXT_INPUT_CLASSES, "inputmode": "numeric", "autocomplete": "off"}

    def to_python(self, value):
        if isinstance(value, str) and re.fullmatch(r"\s*\d{1,3}(\.\d{3})+\s*", value):
            value = value.replace(".", "")
        return super().to_python(value)


class ServisForm(forms.ModelForm):
    km = AngkaField(label="KM saat servis", max_value=2_147_483_647)
    biaya = AngkaField(label="Biaya (Rp)", max_value=9_223_372_036_854_775_807)

    class Meta:
        model = Servis
        fields = ["tanggal", "jenis_servis", "km", "bengkel", "biaya", "keterangan"]
        widgets = {
            "tanggal": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": TEXT_INPUT_CLASSES}),
            "jenis_servis": forms.TextInput(attrs={
                "class": TEXT_INPUT_CLASSES, "list": "jenis-servis", "placeholder": "Ganti oli", "autocomplete": "off",
            }),
            "bengkel": forms.TextInput(attrs={"class": TEXT_INPUT_CLASSES}),
            "keterangan": forms.Textarea(attrs={"class": TEXT_INPUT_CLASSES, "rows": 2}),
        }
        error_messages = {
            "tanggal": {"required": "Tanggal servis wajib diisi."},
            "jenis_servis": {"required": "Jenis servis wajib diisi."},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        hari_ini = timezone.localdate()
        self.fields["tanggal"].initial = hari_ini
        self.fields["tanggal"].widget.attrs["max"] = hari_ini.isoformat()

    def clean_tanggal(self):
        tanggal = self.cleaned_data["tanggal"]
        if tanggal > timezone.localdate():
            raise forms.ValidationError("Tanggal ini belum lewat. Catat servis setelah dikerjakan.")
        return tanggal


def boleh_catat(user):
    return roles.boleh_ubah_laporan(user)


@login_required
def servis_catat(request, uid):
    """The form in the dashboard's modal, and POST: save the service. The
    query string is the list's own (card, search, page), to go back to it."""
    from .views import _cakupan_dashboard

    if not boleh_catat(request.user):
        raise PermissionDenied
    vehicle = get_object_or_404(dashboard._kendaraan(_cakupan_dashboard(request)), uuid=uid)
    konteks = {"vehicle": vehicle, "query": request.GET.urlencode()}
    form = ServisForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        servis = form.save(commit=False)
        servis.vehicle, servis.dicatat_oleh = vehicle, request.user
        with transaction.atomic():
            # The row lock makes a second send wait for the first and see it.
            Vehicle.objects.select_for_update().filter(pk=vehicle.pk).first()
            if not Servis.objects.filter(
                vehicle=vehicle, dicatat_oleh=request.user, tanggal=servis.tanggal, jenis_servis=servis.jenis_servis,
                km=servis.km, dibuat_pada__gte=timezone.now() - datetime.timedelta(seconds=KIRIM_GANDA_DETIK),
            ).exists():
                servis.save()
        konteks.update(tercatat=servis, alasan=_alasan(vehicle))
        response = render(request, "accounts/_servis_form.html", konteks)
        # The dashboard's numbers are those of its page load: it reloads once the modal closes.
        response["HX-Trigger"] = "servis-tercatat"
        return response
    konteks.update(form=form, alasan=_alasan(vehicle), riwayat=vehicle.servis.all()[:RIWAYAT_MAKS])
    return render(request, "accounts/_servis_form.html", konteks)


def _alasan(vehicle):
    return km_jadwal.perlu_servis([vehicle]).get(vehicle.pk, "")
