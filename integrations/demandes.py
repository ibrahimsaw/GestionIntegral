"""Lecture signée par le module Dolibarr, sans opération commerciale côté Django."""
import hashlib
import hmac
import re
import time
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from campaigns.models import DemandeReservation
from campaigns.views import recap_tarification_demande
from .api import DolibarrError, configuration
from .models import ClientDolibarr, TiersSynchronise


def donnees_demande(demande, source):
    if demande.statut not in ("en_cours", "validee"):
        raise DolibarrError("La demande doit être en cours de traitement ou validée.")
    if not demande.client_id or not demande.client.actif or demande.client.reference == "CLI-INTEGRAL":
        raise DolibarrError("Rattachez la demande à un client actif.")
    lien = ClientDolibarr.objects.filter(source=source, client_id=demande.client_id).first()
    if not lien:
        raise DolibarrError(f"Rapprochez le client {demande.client.reference} dans l’annuaire Dolibarr.")
    tiers = TiersSynchronise.objects.filter(source=source, dolibarr_id=lien.dolibarr_id,
                                             est_client=True, actif=True).first()
    if not tiers:
        raise DolibarrError("Client absent ou inactif. Synchronisez l’annuaire.")
    if demande.supports_souhaites.exists():
        raise DolibarrError("Supports sans tarification par face. Vérifiez les prestations manuellement.")
    recap = recap_tarification_demande(demande, inclure_tarifs_vides=True)
    lignes = []
    def ajouter(libelle, quantite, prix):
        prix = Decimal(str(prix))
        if not prix.is_finite() or prix < 0 or quantite <= 0:
            raise DolibarrError("Quantité ou prix invalide.")
        lignes.append(dict(description=libelle, quantite=quantite, pu_ht=str(prix),
                           total_ht=str(prix * quantite)))

    coefficient = demande.coefficient_tarification
    for ligne in recap["tarifs_lignes"]:
        if ligne["prix"] is None or ligne["prix"] <= 0:
            raise DolibarrError("Tarif manquant ou nul. Complétez les tarifs de la demande.")
        detail = " · ".join(filter(None, [ligne["label"], ligne["ville"]]))
        if ligne["code"].startswith("confrere:"):
            detail += " · réseau partenaire"
        detail += f" · {ligne['quantite']} face(s) × {coefficient} période(s)"
        if ligne["remise"]:
            detail += f" · tarif brut {ligne['prix']}, net {ligne['prix_net']}"
        ajouter("Location · " + detail, ligne["quantite"] * coefficient, ligne["prix_net"])
    for ligne in recap["frais_lignes"]:
        detail = ligne["label"].split(" — ", 1)[-1]
        for cle, titre in (("affichage", "Affichage"), ("impression", "Impression")):
            if ligne[cle]:
                ajouter(f"{titre} · {detail}", ligne["quantite"], ligne[cle])
        for item in ligne["impressions"]:
            ajouter(f"Impression {item['label']} · {detail}", item["quantite"], item["prix"])
    total = recap["total_estimatif"]
    if total <= 0 or sum(Decimal(l["total_ht"]) for l in lignes) != total:
        raise DolibarrError("Total HT nul ou incohérent. Vérifiez les tarifs.")
    tva = Decimal(settings.GI_TVA.replace(",", "."))
    if not tva.is_finite() or not 0 <= tva <= 100:
        raise DolibarrError("Taux de TVA invalide.")
    return dict(reference=demande.reference, client_id=tiers.dolibarr_id, client=tiers.nom,
                code_client=tiers.code_client, campagne=demande.nom_campagne,
                debut=demande.date_debut_souhaitee.isoformat(), fin=demande.date_fin_souhaitee.isoformat(),
                lignes=lignes, total_ht=str(total), tva=str(tva))


@require_GET
@never_cache
def demande_api(request, reference):
    secret = settings.GI_DEMANDES_SECRET
    date = request.headers.get("X-GI-Time", "")
    signature = request.headers.get("X-GI-Signature", "")
    if (not request.is_secure() or len(secret) < 32 or not re.fullmatch("[0-9]{10}", date)
            or abs(time.time() - int(date)) > 90 or not re.fullmatch("[0-9a-f]{64}", signature)
            or not hmac.compare_digest(signature, hmac.new(secret.encode(),
                f"{date}:{reference}".encode(), hashlib.sha256).hexdigest())):
        return JsonResponse({"erreur": "Accès refusé."}, status=403)
    try:
        config = configuration()
        demande = DemandeReservation.objects.select_related("client").prefetch_related(
            "faces_souhaitees__support").get(reference=reference)
        return JsonResponse(donnees_demande(demande, config.source))
    except DemandeReservation.DoesNotExist:
        return JsonResponse({"erreur": "Référence introuvable."}, status=404)
    except DolibarrError as exc:
        return JsonResponse({"erreur": str(exc)}, status=422)
    except (InvalidOperation, ValueError, KeyError, TypeError):
        return JsonResponse({"erreur": "Tarification à vérifier dans GestionIntegral."}, status=422)
