from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render, get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accounts.decorators import admin_required
from inventory.models import Fournisseur
from .api import DolibarrAPI, DolibarrError, Tiers, _text, positive_id
from .models import TiersSynchronise, ClientDolibarr
from .services import corriger, log, normalized


def synchroniser(api, user=None):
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
                                 rccm=_text(obj, "idprof1"), ifu=_text(obj, "idprof2"),
                                 est_client=client, est_fournisseur=fournisseur,
                                 code_client=_text(obj, "code_client"),
                                 code_fournisseur=_text(obj, "code_fournisseur"))
        if len(objets) < api.PAGE_SIZE:
            break
    else:
        raise DolibarrError("Limite de pagination atteinte.")
    with transaction.atomic():
        liens = {l.dolibarr_id: l for l in ClientDolibarr.objects.filter(
            source=api.config.source).exclude(client__reference="CLI-INTEGRAL").select_related("client")}
        for ident, valeurs in lignes.items():
            tiers, _ = TiersSynchronise.objects.update_or_create(
                source=api.config.source, dolibarr_id=ident, defaults=valeurs)
            if not tiers.actif:
                continue
            fiches = []
            if tiers.est_client and ident in liens:
                lien = liens[ident]
                fiches.append(lien.client)
                if tiers.code_client and lien.code_client != tiers.code_client:
                    lien.code_client = tiers.code_client[:128]
                    lien.save(update_fields=["code_client", "updated_at"])
            if tiers.est_fournisseur and tiers.fournisseur_id and not tiers.fournisseur.archive:
                fiches.append(tiers.fournisseur)
            for fiche in fiches:
                champs = corriger(fiche, tiers)
                if champs:
                    log(user, "synchronisation", True,
                        f"{fiche._meta.model_name} #{fiche.pk} · {champs}", ident)
    return (sum(v["est_client"] for v in lignes.values()),
            sum(v["est_fournisseur"] for v in lignes.values()))


@transaction.atomic
def rapprocher(tiers, choix):
    if not tiers.est_fournisseur or not tiers.actif or tiers.fournisseur_id:
        raise DolibarrError("Fournisseur inactif ou déjà lié.")
    if choix == "nouveau":
        if any(normalized(n) == normalized(tiers.nom)
               for n in Fournisseur.objects.values_list("nom", flat=True)):
            raise DolibarrError("Une fiche porte déjà ce nom. Sélectionnez-la.")
        fiche = Fournisseur(nom=tiers.nom, confirmation_automatique=False)
        fiche.full_clean()
        fiche.save()
    else:
        fiche = get_object_or_404(Fournisseur, pk=positive_id(choix), archive=False)
    if not TiersSynchronise.objects.filter(pk=tiers.pk, synchronise_le=tiers.synchronise_le,
                                          fournisseur=None).update(fournisseur=fiche):
        raise DolibarrError("Fiche modifiée, rechargez la page.")
    return fiche, corriger(fiche, tiers)


@admin_required
@require_http_methods(["GET", "POST"])
@never_cache
def annuaire(request):
    try:
        api = DolibarrAPI()
        qs = TiersSynchronise.objects.filter(source=api.config.source).select_related("fournisseur")
        if request.method == "POST":
            if request.POST.get("action") == "sync":
                c, f = synchroniser(api, request.user)
                msg = f"{c} clients et {f} fournisseurs synchronisés."
                log(request.user, "annuaire", True, msg)
            else:
                tiers = get_object_or_404(qs, pk=positive_id(request.POST.get("tiers")))
                if request.POST.get("version") != tiers.synchronise_le.isoformat():
                    raise DolibarrError("Annuaire actualisé. Rechargez la fiche.")
                fiche, champs = rapprocher(tiers, request.POST.get("choix"))
                msg = f"{fiche.nom} lié. Champs corrigés : {champs or 'aucun'}."
                log(request.user, "fournisseur", True, msg, tiers.dolibarr_id)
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
        "fournisseurs": Fournisseur.objects.filter(archive=False, tiers_dolibarr=None).order_by("nom"),
    })
