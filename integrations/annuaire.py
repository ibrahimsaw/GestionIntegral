from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render, get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accounts.decorators import admin_required
from inventory.models import Confrere
from .api import DolibarrAPI, DolibarrError, Tiers, _text, positive_id
from .models import TiersSynchronise, ClientDolibarr
from .services import log, normalized


def synchroniser(api):
    # Une seule lecture par tiers, y compris pour les sociétés à double rôle.
    vus, lignes = set(), {}
    for page in range(10000):
        objets = api._get("thirdparties", {
            "mode": 0, "limit": api.PAGE_SIZE, "page": page,
            "sortfield": "t.rowid", "sortorder": "ASC",
        }, empty_list=True)
        if not isinstance(objets, list) or len(objets) > api.PAGE_SIZE:
            raise DolibarrError("Page de tiers invalide.")
        for obj in objets:
            if not isinstance(obj, dict):
                raise DolibarrError("Tiers invalide.")
            ident = positive_id(obj.get("id"))
            if ident in vus:
                raise DolibarrError("Pagination incohérente. Relancez la synchronisation.")
            vus.add(ident)
            client = str(obj.get("client")) in ("1", "3")
            fournisseur = str(obj.get("fournisseur")) == "1"
            if not (client or fournisseur):
                continue
            t = Tiers.from_json(obj, fournisseur=fournisseur)
            lignes[ident] = dict(nom=t.nom, actif=t.actif, email=t.email, telephone=t.telephone,
                                 adresse=t.adresse, ville=_text(obj, "town"),
                                 est_client=client, est_fournisseur=fournisseur,
                                 code_client=_text(obj, "code_client"),
                                 code_fournisseur=_text(obj, "code_fournisseur"))
        if len(objets) < api.PAGE_SIZE:
            break
    else:
        raise DolibarrError("Limite de pagination atteinte.")
    with transaction.atomic():
        for ident, valeurs in lignes.items():
            TiersSynchronise.objects.update_or_create(
                source=api.config.source, dolibarr_id=ident, defaults=valeurs)
    return (sum(v["est_client"] for v in lignes.values()),
            sum(v["est_fournisseur"] for v in lignes.values()))


@transaction.atomic
def rapprocher(tiers, choix):
    if not tiers.est_fournisseur or not tiers.actif or tiers.confrere_id:
        raise DolibarrError("Fournisseur inactif ou déjà lié.")
    if choix == "nouveau":
        if any(normalized(n) == normalized(tiers.nom)
               for n in Confrere.objects.values_list("nom", flat=True)):
            raise DolibarrError("Un confrère porte déjà ce nom. Sélectionnez-le.")
        confrere = Confrere(nom=tiers.nom, ville=tiers.ville, email=tiers.email,
                            telephone=tiers.telephone, confirmation_automatique=False)
        confrere.full_clean()
        confrere.save()
    else:
        confrere = get_object_or_404(Confrere, pk=positive_id(choix), archive=False)
    if not TiersSynchronise.objects.filter(pk=tiers.pk, confrere=None,
                                          synchronise_le=tiers.synchronise_le).update(confrere=confrere):
        raise DolibarrError("Fiche modifiée, rechargez la page.")


@admin_required
@require_http_methods(["GET", "POST"])
@never_cache
def annuaire(request):
    try:
        api = DolibarrAPI()
        qs = TiersSynchronise.objects.filter(source=api.config.source).select_related("confrere")
        if request.method == "POST":
            if request.POST.get("action") == "sync":
                c, f = synchroniser(api)
                msg = f"{c} clients et {f} fournisseurs synchronisés."
                log(request.user, "annuaire", True, msg)
            else:
                tiers = get_object_or_404(qs, pk=positive_id(request.POST.get("tiers")))
                rapprocher(tiers, request.POST.get("choix"))
                msg = "Fournisseur associé au confrère."
                log(request.user, "confrere", True, msg, tiers.dolibarr_id)
            messages.success(request, msg)
            return redirect("dolibarr:annuaire")
    except (DolibarrError, IntegrityError, ValidationError) as exc:
        messages.error(request, str(exc) if isinstance(exc, DolibarrError) else
                       "Données invalides ou association déjà utilisée.")
        return redirect("dolibarr:dashboard")
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role")
    if role in ("client", "fournisseur"):
        qs = qs.filter(**{"est_" + role: True})
    if q:
        qs = qs.filter(Q(nom__icontains=q) | Q(code_client__icontains=q) |
                       Q(code_fournisseur__icontains=q) | Q(email__icontains=q))
    return render(request, "integrations/annuaire.html", {
        "page": Paginator(qs, 30).get_page(request.GET.get("page")),
        "q": q, "role": role or "",
        "liens": set(ClientDolibarr.objects.filter(source=api.config.source)
                     .values_list("dolibarr_id", flat=True)),
        "confreres": Confrere.objects.filter(archive=False, tiers_dolibarr=None).order_by("nom"),
    })
