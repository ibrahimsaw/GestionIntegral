from difflib import SequenceMatcher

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
from .services import corriger, log, normalized, phone


def _appliquer_tri(request, queryset, fields, default_sort="nom"):
    sort_key = request.GET.get("sort", default_sort)
    if sort_key not in fields:
        sort_key = default_sort
    sort_dir = request.GET.get("dir", "asc")
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"

    order_field = fields[sort_key]
    queryset = queryset.order_by(
        f"-{order_field}" if sort_dir == "desc" else order_field,
        "pk",
    )

    base_params = request.GET.copy()
    sort_links = {}
    for key in fields:
        params = base_params.copy()
        params["sort"] = key
        params["dir"] = "desc" if sort_key == key and sort_dir == "asc" else "asc"
        params.pop("page", None)
        sort_links[key] = params.urlencode()

    return queryset, {
        "sort_links": sort_links,
        "sort_key": sort_key,
        "sort_dir": sort_dir,
    }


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
        fiche = get_object_or_404(
            Fournisseur.objects.filter(archive=False, tiers_dolibarr__isnull=True),
            pk=positive_id(choix),
        )
    if not TiersSynchronise.objects.filter(pk=tiers.pk, synchronise_le=tiers.synchronise_le,
                                          fournisseur=None).update(fournisseur=fiche):
        raise DolibarrError("Fiche modifiée, rechargez la page.")
    return fiche, corriger(fiche, tiers)


def candidats_fournisseurs(tiers, fournisseurs):
    nom = normalized(tiers.nom)
    email = tiers.email.casefold().strip()
    telephone = phone(tiers.telephone)
    rccm = normalized(tiers.rccm)
    ifu = normalized(tiers.ifu)
    candidats = []
    for fournisseur in fournisseurs:
        raisons = []
        nom_local = normalized(fournisseur.nom)
        if nom and nom == nom_local:
            raisons.append("Nom")
        elif len(nom) >= 5 and len(nom_local) >= 5 and SequenceMatcher(
                None, nom, nom_local).ratio() >= .87:
            raisons.append("Nom proche")
        if email and email == fournisseur.email.casefold().strip():
            raisons.append("E-mail")
        if telephone and telephone == phone(fournisseur.telephone):
            raisons.append("Téléphone")
        if rccm and rccm == normalized(fournisseur.rccm):
            raisons.append("RCCM")
        if ifu and ifu == normalized(fournisseur.ifu):
            raisons.append("IFU")
        if raisons:
            candidats.append((fournisseur, ", ".join(raisons)))
    return candidats


@admin_required
@require_http_methods(["GET", "POST"])
@never_cache
def fournisseur_list(request):
    try:
        api = DolibarrAPI()
    except DolibarrError as exc:
        messages.error(request, str(exc))
        return redirect("dolibarr:dashboard")

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "sync":
                clients, fournisseurs = synchroniser(api, request.user)
                detail = f"{clients} clients et {fournisseurs} fournisseurs synchronisés."
                log(request.user, "synchronisation", True, detail)
                messages.success(request, detail)
                return redirect("dolibarr:fournisseurs")
            if action != "associate":
                raise DolibarrError("Action invalide.")
            if request.POST.get("confirm") != "1":
                raise DolibarrError("Veuillez confirmer explicitement cette association.")
            tiers = get_object_or_404(
                TiersSynchronise.objects.filter(source=api.config.source),
                pk=positive_id(request.POST.get("tiers")),
                est_fournisseur=True,
            )
            if request.POST.get("version") != tiers.synchronise_le.isoformat():
                raise DolibarrError("Fournisseur actualisé. Rechargez la fiche.")
            fiche, champs = rapprocher(tiers, request.POST.get("choix"))
            detail = f"{fiche.nom} lié. Champs corrigés : {champs or 'aucun'}."
            log(request.user, "fournisseur", True, detail, tiers.dolibarr_id)
            messages.success(request, detail)
            return redirect("dolibarr:fournisseur_detail", tiers_id=tiers.pk)
        except (DolibarrError, IntegrityError, ValidationError) as exc:
            messages.error(request, str(exc) if isinstance(exc, DolibarrError) else
                           "Données invalides ou association déjà utilisée.")
            if action == "associate":
                try:
                    return redirect(
                        "dolibarr:fournisseur_detail",
                        tiers_id=positive_id(request.POST.get("tiers")),
                    )
                except DolibarrError:
                    pass
            return redirect("dolibarr:fournisseurs")

    query = request.GET.get("q", "").strip()[:200]
    tiers = TiersSynchronise.objects.filter(
        source=api.config.source,
        est_fournisseur=True,
    ).select_related("fournisseur")
    if query:
        tiers = tiers.filter(
            Q(nom__icontains=query)
            | Q(code_fournisseur__icontains=query)
            | Q(email__icontains=query)
            | Q(telephone__icontains=query)
            | Q(ville__icontains=query)
            | Q(rccm__icontains=query)
            | Q(ifu__icontains=query)
        )
    tiers, sort_context = _appliquer_tri(request, tiers, {
        "nom": "nom",
        "telephone": "telephone",
        "rccm": "rccm",
        "actif": "actif",
        "association": "fournisseur__nom",
    })
    page = Paginator(tiers, 30).get_page(request.GET.get("page"))
    return render(request, "integrations/fournisseur.html", {
        "page": page,
        "page_obj": page,
        "paginator": page.paginator,
        "is_paginated": page.has_other_pages(),
        "q": query,
        **sort_context,
    })


@admin_required
@require_http_methods(["GET"])
@never_cache
def fournisseur_detail(request, tiers_id):
    try:
        api = DolibarrAPI()
    except DolibarrError as exc:
        messages.error(request, str(exc))
        return redirect("dolibarr:dashboard")

    tiers = get_object_or_404(
        TiersSynchronise.objects.select_related("fournisseur"),
        source=api.config.source,
        pk=tiers_id,
        est_fournisseur=True,
    )
    fournisseurs = Fournisseur.objects.filter(
        archive=False,
        tiers_dolibarr__isnull=True,
    )
    query = request.GET.get("q", "").strip()[:200]
    matches = [] if tiers.fournisseur_id else candidats_fournisseurs(tiers, fournisseurs)
    results = Fournisseur.objects.none()
    if query and not tiers.fournisseur_id:
        results = fournisseurs.filter(
            Q(nom__icontains=query)
            | Q(email__icontains=query)
            | Q(telephone__icontains=query)
            | Q(ville__icontains=query)
            | Q(rccm__icontains=query)
            | Q(ifu__icontains=query)
        )[:50]
    return render(request, "integrations/fournisseur_detail.html", {
        "t": tiers,
        "matches": matches,
        "results": results,
        "q": query,
    })
