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

from branding.models import BrandingDevis
from campaigns.exploitation_models import CommandeExploitation
from campaigns.models import DemandeReservation
from inventory.models import MaintenancePurchaseOrder
from campaigns.views import recap_tarification_dossier
from .api import DolibarrError, configuration
from .models import ClientDolibarr, TiersSynchronise


def ligne_ecran(demande):
    from campaigns.exploitation_views import montant_client_dossier

    config = demande.configuration_ecran
    campagne = demande.campagne
    if not isinstance(config, dict):
        raise DolibarrError("Configuration écran invalide.")
    if config.get("contrat_id") or (campagne and campagne.contrat_id):
        raise DolibarrError("Diffusion couverte par un contrat. Vérifiez la facturation du contrat.")
    if demande.faces_souhaitees.exists() or demande.panneaux_confreres:
        raise DolibarrError("Demande mixte : vérifiez les prestations écran et panneaux.")
    ecrans = list(demande.supports_souhaites.order_by("code"))
    ids = {int(pk) for pk in config.get("supports", []) + config.get("supports_bloc2", [])}
    if (not ecrans or any(s.type_support != "ecran" for s in ecrans)
            or ids != {s.pk for s in ecrans} or (campagne and campagne.type_support != "ecran")):
        raise DolibarrError("Vérifiez les écrans sélectionnés dans la demande.")

    total = montant_client_dossier(demande)
    if total is None or not total.is_finite() or total <= 0:
        raise DolibarrError("Renseignez un tarif de diffusion écran dans GestionIntegral.")
    forfait = config.get("prix_global")
    prix = config.get("prix_unitaire_spot")
    spots = config.get("nombre_spots")
    if campagne and campagne.prix_global is not None:
        forfait = campagne.prix_global
    elif campagne and campagne.prix:
        forfait = None
        prix = campagne.prix
        spots = campagne.calculer_nombre_spots()
    if not str(spots).isdigit() or int(spots) <= 0:
        raise DolibarrError("Nombre de spots manquant ou nul. Vérifiez la simulation écran.")
    spots = int(spots)
    libelle = "Diffusion écran · " + ", ".join(f"{s.code} ({s.nom})" for s in ecrans)
    libelle += f" · {spots} spots de {config['duree_passage']} s"
    libelle += f" · toutes les {config['frequence']} s · {config['tranches_horaires']}"
    if config.get("jours_ajout"):
        libelle += (f" · complément de {config['jours_ajout']} j"
                    f" toutes les {config['frequence_ajout']} s · {config['tranches_ajout']}")
    if forfait not in (None, ""):
        return libelle + " · forfait", 1, Decimal(str(forfait)), total
    if not prix:
        raise DolibarrError("Prix par spot absent. Complétez la tarification écran.")
    return libelle, spots, Decimal(str(prix)), total


class ClientNonLie(DolibarrError):
    """Le gestionnaire doit rapprocher le client dans l’annuaire."""


def client_lie(demande, source):
    if not demande.client_id or not demande.client.actif or demande.client.reference == "CLI-INTEGRAL":
        raise DolibarrError("Rattachez la demande à un client actif.")
    lien = ClientDolibarr.objects.filter(source=source, client_id=demande.client_id).first()
    if not lien:
        raise ClientNonLie(f"Rapprochez le client {demande.client.reference} dans l’annuaire Dolibarr.")
    tiers = TiersSynchronise.objects.filter(source=source, dolibarr_id=lien.dolibarr_id,
                                             est_client=True, actif=True).first()
    if not tiers:
        raise DolibarrError("Client absent ou inactif. Synchronisez l’annuaire.")
    return tiers


def donnees_demande(demande, source):
    if demande.statut not in ("en_cours", "validee"):
        raise DolibarrError("La demande doit être en cours de traitement ou validée.")
    tiers = client_lie(demande, source)
    lignes = []
    def ajouter(libelle, quantite, prix):
        prix = Decimal(str(prix))
        if not prix.is_finite() or prix < 0 or quantite <= 0:
            raise DolibarrError("Quantité ou prix invalide.")
        lignes.append(dict(description=libelle, quantite=quantite, pu_ht=str(prix),
                           total_ht=str(prix * quantite)))

    if demande.configuration_ecran:
        libelle, quantite, prix, total = ligne_ecran(demande)
        ajouter(libelle, quantite, prix)
    else:
        if demande.supports_souhaites.exists():
            raise DolibarrError("Supports sans tarification par face. Vérifiez les prestations manuellement.")
        total = ajouter_panneaux(demande, ajouter)
    if total <= 0 or sum(Decimal(l["total_ht"]) for l in lignes) != total:
        raise DolibarrError("Total HT nul ou incohérent. Vérifiez les tarifs.")
    tva = Decimal(settings.GI_TVA.replace(",", "."))
    if not tva.is_finite() or not 0 <= tva <= 100:
        raise DolibarrError("Taux de TVA invalide.")
    return dict(reference=demande.reference, client_id=tiers.dolibarr_id, client=tiers.nom,
                code_client=tiers.code_client, campagne=demande.nom_campagne,
                debut=demande.date_debut_souhaitee.isoformat(), fin=demande.date_fin_souhaitee.isoformat(),
                lignes=lignes, total_ht=str(total), tva=str(tva))


def ajouter_panneaux(demande, ajouter):
    dossier = getattr(demande, 'exploitation', None)
    campagnes = dossier.campagnes.all() if dossier else ()
    recap = recap_tarification_dossier(demande, campagnes, inclure_tarifs_vides=True)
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
    passages = recap["passages"]
    if not passages:
        return recap["total_estimatif"]
    for ligne in recap["frais_lignes"]:
        detail = ligne["label"].split(" — ", 1)[-1]
        if passages > 1:
            detail += f" · {passages} campagnes"
        for cle, titre in (("affichage", "Pose"), ("impression", "Impression")):
            if ligne[cle]:
                ajouter(f"{titre} · {detail}", ligne["quantite"] * passages, ligne[cle])
        for item in ligne["impressions"]:
            ajouter(f"Impression {item['label']} · {detail}", item["quantite"] * passages, item["prix"])
    return recap["total_estimatif"]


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
        return JsonResponse(document_import(reference, config.source))
    except REFERENCES_ABSENTES:
        return JsonResponse({"erreur": "Référence introuvable."}, status=404)
    except DolibarrError as exc:
        return JsonResponse({"erreur": str(exc)}, status=422)
    except (InvalidOperation, ValueError, KeyError, TypeError):
        return JsonResponse({"erreur": "Tarification à vérifier dans GestionIntegral."}, status=422)


def ligne_import(description, quantite, prix, montant, produit=False):
    quantite, prix, montant = (Decimal(str(v)) for v in (quantite, prix, montant))
    if (not description.strip() or not all(v.is_finite() for v in (quantite, prix, montant))
            or quantite <= 0 or prix < 0 or montant < 0):
        raise DolibarrError("Vérifiez les désignations, quantités et prix.")
    if quantite * prix != montant:
        # Conserver l’arrondi de la ligne GI sans modifier silencieusement le prix.
        description += f" · {quantite} × {prix} (montant arrondi dans GI)"
        quantite, prix = 1, montant
    return dict(description=description, quantite=str(quantite), pu_ht=str(prix),
                total_ht=str(montant), produit=produit)


def total_verifie(lignes, total):
    if total <= 0 or sum(Decimal(l["total_ht"]) for l in lignes) != total:
        raise DolibarrError("Montant nul ou incohérent. Vérifiez les lignes dans GestionIntegral.")
    return str(total)


def donnees_branding(reference, source):
    demande = BrandingDevis.objects.select_related("client").get(reference=reference)
    if demande.statut == BrandingDevis.Statut.REFUSE:
        raise DolibarrError("Cette demande de branding est refusée.")
    tiers = client_lie(demande, source)
    lignes = [ligne_import(l.designation, l.quantite, l.prix_unitaire, l.total_ht)
              for l in demande.lignes.all()]
    infos = ["Branding", demande.reference_client]
    if demande.date_livraison:
        infos.append(f"Livraison prévue le {demande.date_livraison:%d/%m/%Y}")
    return dict(reference=reference, client_id=tiers.dolibarr_id, client=tiers.nom,
                code_client=tiers.code_client, libelle=" · ".join(filter(None, infos)),
                lignes=lignes, total_ht=total_verifie(lignes, demande.total_ht))


def ligne_prestation(ligne):
    details = [ligne.description, ligne.affiche_libelle, ligne.complement, ligne.format_libelle,
               ligne.get_type_impression_display(), ligne.ville, ligne.lieux]
    quantite = ligne.quantite
    if ligne.unite.lower() in {"m²", "m2"} and ligne.surface_unitaire:
        details.append(f"{quantite} × {ligne.surface_unitaire} m²")
        quantite = ligne.surface_totale
    elif ligne.unite:
        details.append(ligne.unite)
    article = ligne_import(" · ".join(dict.fromkeys(filter(None, details))), quantite,
                           ligne.prix_unitaire, ligne.total)
    article["type_impression"] = ligne.type_impression or (
        ligne.tarif.type_impression if ligne.tarif_id else "")
    return article


def donnees_fiche(reference, source):
    pk = int(reference.rsplit("-", 1)[1])
    materiel = reference.startswith("BC-MAINT-")
    if materiel:
        fiche = MaintenancePurchaseOrder.objects.select_related("maintenance__support").get(pk=pk)
        annulee = fiche.cancelled_at
    else:
        fiche = CommandeExploitation.objects.defer("pdf").select_related("campagne").prefetch_related(
            "lignes__tarif").get(pk=pk)
        annulee = fiche.annulee_le
    if fiche.reference != reference or annulee or (not materiel and not fiche.emis_le):
        raise DolibarrError("Vérifiez la référence. La fiche doit être émise et non annulée.")
    tiers = TiersSynchronise.objects.filter(
        source=source, fournisseur_id=fiche.prestataire_id, fournisseur__archive=False,
        est_fournisseur=True, actif=True).first()
    if not tiers:
        raise DolibarrError("Associez la fiche à un fournisseur actif lié à Dolibarr.")
    if materiel:
        libelle = f"Maintenance · {fiche.maintenance.support.code}"
        lignes = []
        for article in fiche.lines:
            qte, prix = Decimal(str(article["quantity"])), Decimal(str(article["price"]))
            if qte * prix != Decimal(str(article["amount"])):
                raise DolibarrError("Montant d’article de maintenance incohérent.")
            lignes.append(ligne_import(article["designation"], qte, prix, qte * prix, produit=True))
    else:
        infos = [fiche.get_nature_display(), fiche.campagne.nom, fiche.lieu_livraison]
        if fiche.prevu_le:
            infos.append(f"Prévu le {fiche.prevu_le:%d/%m/%Y}")
        libelle = " · ".join(filter(None, infos))
        lignes = [ligne_prestation(l) for l in fiche.lignes.all()]
    return dict(reference=reference, fournisseur_id=tiers.dolibarr_id, fournisseur=tiers.nom,
                code_fournisseur=tiers.code_fournisseur, libelle=libelle, lignes=lignes,
                total_ht=total_verifie(lignes, fiche.total))


REFERENCES_ABSENTES = (DemandeReservation.DoesNotExist, CommandeExploitation.DoesNotExist,
                       MaintenancePurchaseOrder.DoesNotExist, BrandingDevis.DoesNotExist)


def document_import(reference, source):
    if re.fullmatch(r"BC-(?:MAINT-)?[0-9]{5,18}", reference):
        return donnees_fiche(reference, source)
    if re.fullmatch(r"[A-Z0-9_-]+/[0-9]{4}-[0-9]{4,12}", reference):
        return donnees_branding(reference, source)
    demande = DemandeReservation.objects.select_related("client").prefetch_related(
        "faces_souhaitees__support").get(reference=reference)
    return donnees_demande(demande, source)
