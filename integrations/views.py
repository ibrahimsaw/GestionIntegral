from dataclasses import asdict
from decimal import InvalidOperation

from django.contrib import messages
from django.core import signing
from django.db import IntegrityError, OperationalError
from django.db.models import Q
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from accounts.decorators import admin_required
from campaigns.models import Client, DemandeReservation
from .demandes import donnees_demande
from .api import DolibarrAPI, DolibarrError, configuration, positive_id
from .models import ClientDolibarr, JournalDolibarr
from .services import apply, candidates, import_values, local_clients, log

SALT = "integrations.dolibarr.confirm.v1"


@admin_required
@require_GET
@never_cache
def dashboard(request):
    config = None
    error = ""
    reference = request.GET.get("demande", "").strip().upper()
    apercu, alerte, recherche_client = None, "", ""
    try:
        config = configuration()
    except DolibarrError as exc:
        error = str(exc)
    if config and reference:
        try:
            demande = DemandeReservation.objects.select_related("client").prefetch_related(
                "faces_souhaitees__support").get(reference=reference)
            if demande.client_id and not ClientDolibarr.objects.filter(
                    source=config.source, client_id=demande.client_id).exists():
                recherche_client = demande.client.nom
            apercu = donnees_demande(demande, config.source)
        except DemandeReservation.DoesNotExist:
            alerte = "Référence introuvable."
        except DolibarrError as exc:
            alerte = str(exc)
        except (InvalidOperation, ValueError, KeyError, TypeError):
            alerte = "Tarification à vérifier."
    links = ClientDolibarr.objects.all()
    current = links.filter(source=config.source) if config else links.none()
    return render(request, "integrations/dashboard.html", {
        "reference": reference, "apercu": apercu, "alerte": alerte, "recherche_client": recherche_client,
        "config": {"base_url": config.base_url, "instance": config.instance} if config else None, "error": error, "linked": current.count(),
        "other": links.count() - current.count(),
        "total": Client.objects.exclude(reference="CLI-INTEGRAL").count(),
        "journal": JournalDolibarr.objects.select_related("utilisateur")[:30],
    })


@admin_required
@require_POST
@never_cache
def test_connection(request):
    try:
        DolibarrAPI().clients()
        log(request.user, "test", True, "Lecture des tiers réussie")
        messages.success(request, "Connexion REST réussie. Lecture des clients autorisée.")
    except DolibarrError as exc:
        log(request.user, "test", False, str(exc))
        messages.error(request, str(exc))
    return redirect("dolibarr:dashboard")


@admin_required
@require_GET
@never_cache
def client_list(request):
    try:
        page = min(max(int(request.GET.get("page", "1")), 1), 10000)
    except ValueError:
        page = 1
    rows = []
    error = ""
    more = False
    try:
        api = DolibarrAPI()
        remotes = api.clients(page - 1)
        more = len(remotes) == api.PAGE_SIZE
        locals_ = local_clients()
        links = {l.dolibarr_id: l for l in ClientDolibarr.objects.filter(source=api.config.source).select_related("client")}
        for tiers in remotes:
            link = links.get(tiers.id)
            matches = [] if link else candidates(tiers, locals_)
            rows.append({"tiers": tiers, "link": link, "matches": matches,
                         "status": "Lié" if link else "À rapprocher" if matches else "Nouveau potentiel"})
    except DolibarrError as exc:
        error = str(exc)
    return render(request, "integrations/clients.html", {
        "rows": rows, "page": page, "previous": page - 1, "next": page + 1,
        "more": more and page < 10000, "error": error,
    })


@admin_required
@require_GET
@never_cache
def client_detail(request, remote_id):
    try:
        api = DolibarrAPI()
        tiers = api.client(remote_id)
    except DolibarrError as exc:
        messages.error(request, str(exc))
        return redirect("dolibarr:clients")
    link = ClientDolibarr.objects.filter(source=api.config.source, dolibarr_id=tiers.id).select_related("client").first()
    matches = [] if link else candidates(tiers, local_clients())
    query = request.GET.get("q", "").strip()[:200]
    results = Client.objects.none()
    if query and not link:
        results = Client.objects.exclude(reference="CLI-INTEGRAL").filter(
            Q(nom__icontains=query) | Q(reference__icontains=query) |
            Q(email__icontains=query) | Q(telephone__icontains=query)
        ).select_related("liaison_dolibarr")[:50]
    import_error = ""
    try:
        import_values(tiers, Client.TYPE_CLIENT)
    except DolibarrError as exc:
        import_error = str(exc)
    token = signing.dumps({"source": api.config.source, "user": request.user.pk, "tiers": asdict(tiers)}, salt=SALT)
    return render(request, "integrations/detail.html", {
        "tiers": tiers, "link": link, "matches": matches, "results": results,
        "q": query, "token": token, "import_error": import_error,
    })


@admin_required
@require_POST
@never_cache
def apply_action(request, remote_id):
    action = request.POST.get("action")
    if action not in {"link", "import", "refresh"}:
        messages.error(request, "Action invalide.")
        return redirect("dolibarr:detail", remote_id=remote_id)
    try:
        if request.POST.get("confirm") != "1":
            raise DolibarrError("Veuillez confirmer explicitement cette action.")
        api = DolibarrAPI()
        tiers = api.client(remote_id)
        try:
            token = signing.loads(request.POST.get("token", ""), salt=SALT, max_age=900)
        except signing.BadSignature:
            raise DolibarrError("Confirmation invalide ou expirée. Rechargez la fiche.") from None
        if token != {"source": api.config.source, "user": request.user.pk, "tiers": asdict(tiers)}:
            raise DolibarrError("Le tiers ou la configuration a changé depuis l’aperçu. Vérifiez de nouveau la fiche.")
        local_id = positive_id(request.POST.get("local_id")) if action in {"link", "refresh"} else None
        client = apply(api.config, tiers, request.user, action, local_id,
                       request.POST.get("type_entite"))
        messages.success(request, f"Opération réussie pour {client.reference}. Aucune écriture dans Dolibarr.")
    except DolibarrError as exc:
        log(request.user, action, False, str(exc), remote_id if 0 < remote_id <= 2**63-1 else None)
        messages.error(request, str(exc))
    except (IntegrityError, OperationalError):
        # Transaction annulée ; aucune répétition automatique.
        messages.error(request, "Opération annulée (conflit ou base occupée). Rechargez la fiche avant de réessayer.")
    return redirect("dolibarr:detail", remote_id=remote_id)
