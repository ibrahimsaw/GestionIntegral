from dataclasses import asdict
from decimal import InvalidOperation

from django.contrib import messages
from django.core.paginator import Paginator
from django.core import signing
from django.db import IntegrityError, OperationalError
from django.db.models import Q
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from accounts.decorators import admin_required
from campaigns.models import Client
from .demandes import REFERENCES_ABSENTES, ClientNonLie, document_import
from .api import DolibarrAPI, DolibarrError, configuration, positive_id
from .models import ClientDolibarr, JournalDolibarr
from .services import apply, candidates, import_contact_data, import_values, local_clients, log

SALT = "integrations.dolibarr.confirm.v1"
CLIENT_SORT_KEYS = ("id", "nom", "rapprochement")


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
            apercu = document_import(reference, config.source)
        except REFERENCES_ABSENTES:
            alerte = "Référence introuvable."
        except DolibarrError as exc:
            alerte = str(exc)
            recherche_client = isinstance(exc, ClientNonLie)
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
    sort_key = request.GET.get("sort", "nom")
    if sort_key not in CLIENT_SORT_KEYS:
        sort_key = "nom"
    sort_dir = request.GET.get("dir", "asc")
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"
    base_params = request.GET.copy()
    client_sort_links = {}
    for key in CLIENT_SORT_KEYS:
        params = base_params.copy()
        params["sort"] = key
        params["dir"] = "desc" if sort_key == key and sort_dir == "asc" else "asc"
        params.pop("page", None)
        client_sort_links[key] = params.urlencode()
    rows = []
    error = ""
    more = False
    try:
        api = DolibarrAPI()
        locals_ = local_clients()
        links = {l.dolibarr_id: l for l in ClientDolibarr.objects.filter(source=api.config.source).select_related("client")}

        def make_rows(tiers_list):
            result = []
            for tiers in tiers_list:
                link = links.get(tiers.id)
                matches = [] if link else candidates(tiers, locals_)
                status_key = "linked" if link else "review" if matches else "new"
                result.append({
                    "tiers": tiers,
                    "link": link,
                    "matches": matches,
                    "status_key": status_key,
                    "status": "Lié" if link else "À rapprocher" if matches else "Nouveau potentiel",
                })
            return result

        if sort_key == "rapprochement":
            remotes = []
            seen = set()
            for remote_page in range(10000):
                page_tiers = api.clients(remote_page, "id", "asc")
                if any(tiers.id in seen for tiers in page_tiers):
                    raise DolibarrError("Pagination incohérente. Relancez le tri.")
                seen.update(tiers.id for tiers in page_tiers)
                remotes.extend(page_tiers)
                if len(page_tiers) < api.PAGE_SIZE:
                    break
            else:
                raise DolibarrError("Limite de pagination atteinte pour le tri.")

            rows = make_rows(remotes)
            status_order = {"linked": 0, "review": 1, "new": 2}
            rows.sort(
                key=lambda row: (
                    status_order[row["status_key"]],
                    row["tiers"].nom.casefold(),
                    row["tiers"].id,
                ),
                reverse=sort_dir == "desc",
            )
            page_obj = Paginator(rows, api.PAGE_SIZE).get_page(page)
            rows = list(page_obj.object_list)
            page = page_obj.number
            more = page_obj.has_next()
        else:
            remotes = api.clients(page - 1, sort_key, sort_dir)
            more = len(remotes) == api.PAGE_SIZE
            rows = make_rows(remotes)
    except DolibarrError as exc:
        error = str(exc)
    previous_params = request.GET.copy()
    previous_params["page"] = max(page - 1, 1)
    next_params = request.GET.copy()
    next_params["page"] = page + 1
    return render(request, "integrations/clients.html", {
        "rows": rows, "page": page, "previous": page - 1, "next": page + 1,
        "more": more and page < 10000, "error": error,
        "client_sort_links": client_sort_links,
        "client_sort_key": sort_key, "client_sort_dir": sort_dir,
        "previous_url": previous_params.urlencode(), "next_url": next_params.urlencode(),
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
    return _render_client_detail(request, api, tiers)


def _render_client_detail(request, api, tiers):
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
    _, import_warnings = import_contact_data(tiers)
    token = signing.dumps({"source": api.config.source, "user": request.user.pk, "tiers": asdict(tiers)}, salt=SALT)
    return render(request, "integrations/detail.html", {
        "tiers": tiers, "link": link, "matches": matches, "results": results,
        "q": query, "token": token, "import_error": import_error,
        "import_warnings": import_warnings,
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
        messages.error(request, "Opération annulée (conflit ou base occupée). Rechargez la fiche avant de réessayer.")
    return redirect("dolibarr:detail", remote_id=remote_id)


@admin_required
@require_POST
@never_cache
def bulk_apply_action(request):
    action = request.POST.get("action")
    if action not in {"link", "import"}:
        messages.error(request, "Action groupée invalide.")
        return redirect("dolibarr:clients")
    if request.POST.get("confirm") != "1":
        messages.error(request, "Veuillez confirmer explicitement l’action groupée.")
        return redirect("dolibarr:clients")

    remote_ids = []
    for value in request.POST.getlist("selected_ids"):
        try:
            remote_id = positive_id(value)
        except (TypeError, ValueError):
            continue
        if remote_id not in remote_ids:
            remote_ids.append(remote_id)
    if not remote_ids:
        messages.warning(request, "Sélectionnez au moins un client.")
        return redirect("dolibarr:clients")
    if len(remote_ids) > 100:
        messages.error(request, "Sélection limitée à 100 clients à la fois.")
        return redirect("dolibarr:clients")

    success = 0
    skipped = 0
    errors = []
    try:
        api = DolibarrAPI()
        for remote_id in remote_ids:
            try:
                tiers = api.client(remote_id)
                if action == "link":
                    matches = candidates(tiers, local_clients())
                    eligible = [
                        (client, reason)
                        for client, reason in matches
                        if not getattr(client, "liaison_dolibarr", None)
                    ]
                    if len(eligible) != 1:
                        skipped += 1
                        continue
                    apply(
                        api.config,
                        tiers,
                        request.user,
                        "link",
                        eligible[0][0].pk,
                        "client",
                    )
                else:
                    if candidates(tiers, local_clients()):
                        skipped += 1
                        continue
                    apply(api.config, tiers, request.user, "import", type_entite="client")
                success += 1
            except DolibarrError as exc:
                skipped += 1
                errors.append(str(exc))
            except (IntegrityError, OperationalError):
                skipped += 1
                errors.append("Conflit de base de données")
    except DolibarrError as exc:
        messages.error(request, str(exc))
        return redirect("dolibarr:clients")

    if success:
        label = "liés automatiquement" if action == "link" else "créés et liés"
        messages.success(request, f"{success} client(s) {label}.")
    if skipped:
        messages.warning(
            request,
            f"{skipped} client(s) ignoré(s) : tiers déjà lié, correspondance absente/ambiguë ou données invalides.",
        )
    if errors:
        messages.error(request, "Premier incident : " + errors[0])
    return redirect("dolibarr:clients")
