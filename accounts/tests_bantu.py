"""Helpers shared by the tests."""


def kode_hapus(client, nama):
    """The delete code (accounts/captcha_hapus.py) for ``nama`` as POST data:
    the one the confirmation dialog put in the session, else a fresh one."""
    sesi = client.session
    kunci = f"captcha_hapus:{nama}"
    if kunci not in sesi:
        sesi[kunci] = "246810"
        sesi.save()
    return {"captcha": sesi[kunci]}


def akun(username, kode, password="rahasia-123"):
    """A user with the role ``kode`` (roles.KEANGGOTAAN): one without a role opens nothing but their profile."""
    from django.contrib.auth.models import Group, User
    from accounts import roles

    if kode == roles.SUPERUSER:
        return User.objects.create_superuser(username=username, password=password)
    user = User.objects.create_user(username=username, password=password)
    user.groups.add(Group.objects.get(name=roles.GROUP_NAMES[kode]))
    return user


def profil(user, **ubah):
    """The biodata of Info Profil, which inspections, repairs and additions are saved under."""
    from accounts.models import Laporan, Satuan

    data = {"nip": "1", "nama": "Budi Santoso", "pangkat": "Kapten", "jabatan": "Teknisi", "foto": "x.jpg", **ubah}
    if "satuan" not in data:
        data["satuan"] = Satuan.objects.get_or_create(nama="Satuan Kerja ABC")[0]
    return Laporan.objects.create(akun=user, **data)


def kode_hapus_user(client, user):
    """The delete code Pengaturan's confirmation dialog shows for ``user``, as POST data."""
    from django.urls import reverse

    client.get(reverse("accounts:user_delete", args=[user.publik.uuid]))
    return {"captcha": client.session[f"delete_captcha_{user.pk}"]}
