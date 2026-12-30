"""A Tim member's Satuan and matra follow their Ketua Tim's.

The reports and the dashboard credit work to the Satuan on the worker's
biodata (Laporan.satuan): a vehicle a member added counts for the member's
unit. A team works for its Ketua Tim's unit, so a member's Satuan is kept the
same as their Ketua Tim's, on the account (AkunPublik.satuan) and on every
biodata of theirs, whenever it could drift apart: a member added or moved to
another team, a member's own biodata or account saved, a Ketua Tim's Satuan
changed (their whole team follows). A Ketua Tim's own account and biodata are
kept the same too: whichever was changed last counts, in Pengaturan or in Info
Profil. `manage.py samakan_satuan_tim` brings data from before this into line.

The matra (AkunPublik.matra) is a team's too: a member with another one would
drop out of their Ketua Tim's dashboard, which shows one matra.
"""
from .models import AkunPublik, Anggota, Laporan


def satuan_ketua(ketua):
    """A Ketua Tim's Satuan: their account's, else their newest biodata's."""
    satuan = AkunPublik.objects.filter(user=ketua).values_list("satuan", flat=True).first()
    if satuan:
        return satuan
    return Laporan.objects.filter(akun=ketua).order_by("-dibuat_pada").values_list("satuan", flat=True).first()


def ketua_dari(user):
    """The Ketua Tim (a User) whose team ``user`` is in, or None."""
    node = Anggota.objects.filter(user=user, depth=2).first()
    return node.get_parent().user if node is not None else None


def satuan_tim(user):
    """The Satuan pk ``user`` must have as a Tim member, or None (not a member,
    or their Ketua Tim has no Satuan yet)."""
    ketua = ketua_dari(user)
    return satuan_ketua(ketua) if ketua is not None else None


def _terapkan(user_ids, satuan):
    if not satuan or not user_ids:
        return 0
    n = AkunPublik.objects.filter(user__in=user_ids).exclude(satuan=satuan).update(satuan=satuan)
    n += Laporan.objects.filter(akun__in=user_ids).exclude(satuan=satuan).update(satuan=satuan)
    return n


def samakan_anggota(user):
    """``user``, a Tim member, onto their Ketua Tim's Satuan."""
    return _terapkan([user.pk], satuan_tim(user))


def samakan_tim(ketua):
    """``ketua`` (account and biodata) and every member of their team onto
    ``ketua``'s Satuan."""
    node = Anggota.objects.filter(user=ketua, depth=1).first()
    if node is None:
        return 0
    anggota = list(node.get_children().values_list("user_id", flat=True))
    return _terapkan([ketua.pk, *anggota], satuan_ketua(ketua))


def samakan(user):
    """After ``user``'s Satuan or team may have changed: a Ketua Tim's team
    follows them; a member follows their Ketua Tim."""
    if Anggota.objects.filter(user=user, depth=1).exists():
        return samakan_tim(user)
    return samakan_anggota(user)


def matra_ketua(node):
    """The matra of the Ketua Tim node ``node``'s team: the Ketua Tim's own,
    else their Admin's, else ""."""
    matra = dict(AkunPublik.objects.filter(user__in=[node.user_id, node.admin_id]).values_list("user", "matra"))
    return matra.get(node.user_id) or matra.get(node.admin_id) or ""


def samakan_matra_tim(node):
    """Every member under the Ketua Tim node ``node`` onto the team's matra
    (when it has none, members keep theirs)."""
    matra = matra_ketua(node)
    if not matra:
        return 0
    anggota = node.get_children().values_list("user_id", flat=True)
    return AkunPublik.objects.filter(user__in=list(anggota)).exclude(matra=matra).update(matra=matra)


def samakan_matra(user):
    """After ``user``'s matra or team may have changed: a Ketua Tim's team
    follows them, a member follows their Ketua Tim, and the teams of an Admin
    whose Ketua Tim have no matra of their own follow the Admin."""
    node = Anggota.objects.filter(user=user).first()
    if node is not None:
        samakan_matra_tim(node if node.is_root() else node.get_parent())
    for ketua in Anggota.objects.filter(admin=user, depth=1, user__publik__matra=""):
        samakan_matra_tim(ketua)


def biodata_disimpan(biodata):
    """After a biodata was saved. A Ketua Tim's newest one sets the Satuan of
    their account, which their team follows."""
    user = biodata.akun
    if Anggota.objects.filter(user=user, depth=1).exists():
        terbaru = Laporan.objects.filter(akun=user).order_by("-dibuat_pada").values_list("pk", flat=True).first()
        if terbaru == biodata.pk:
            AkunPublik.objects.filter(user=user).update(satuan=biodata.satuan_id)
    samakan(user)
