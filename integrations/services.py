"""Rapprochement déterministe ; les suggestions ne constituent jamais une fusion."""
import re
import unicodedata
from difflib import SequenceMatcher

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F

from campaigns.models import Client
from accounts.signals import suppress_client_user_sync
from .api import DolibarrError
from .models import ClientDolibarr, JournalDolibarr, VerrouDolibarr


def normalized(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    return "".join(c for c in value if c.isalnum())


def phone(value):
    value = re.sub(r"\D", "", value)
    if value.startswith("00226") and len(value) == 13:
        value = value[5:]
    if value.startswith("226") and len(value) == 11:
        value = value[3:]
    return value if len(value) >= 8 else ""


def local_clients():
    return list(Client.objects.exclude(reference="CLI-INTEGRAL").select_related("liaison_dolibarr"))


def candidates(tiers, clients):
    name = normalized(tiers.nom)
    email = tiers.email.casefold().strip()
    tel = phone(tiers.telephone)
    code = normalized(tiers.code)
    matches = []
    for client in clients:
        reasons = []
        local_name = normalized(client.nom)
        if name and name == local_name:
            reasons.append("Nom")
        elif len(name) >= 5 and len(local_name) >= 5 and SequenceMatcher(None, name, local_name).ratio() >= .87:
            reasons.append("Nom proche")
        if email and email == client.email.casefold().strip():
            reasons.append("E-mail")
        if tel and tel == phone(client.telephone):
            reasons.append("Téléphone")
        link = getattr(client, "liaison_dolibarr", None)
        if code and (code == normalized(client.reference) or (link and code == normalized(link.code_client))):
            reasons.append("Code")
        if reasons:
            matches.append((client, ", ".join(reasons)))
    return matches


def import_contact_data(tiers):
    values = {}
    omitted = []
    for field, label in (("telephone", "téléphone"), ("email", "e-mail")):
        value = (getattr(tiers, field) or "").strip()
        if not value:
            values[field] = ""
            omitted.append(f"{label} absent")
            continue
        try:
            values[field] = Client._meta.get_field(field).clean(value, None)
        except ValidationError:
            values[field] = ""
            omitted.append(f"{label} invalide")
    return values, omitted


def import_values(tiers, type_entite):
    if not tiers.actif:
        raise DolibarrError("Import bloqué : le tiers doit être actif dans Dolibarr.")
    if type_entite not in dict(Client.TYPE_ENTITE_CHOICES):
        raise DolibarrError("Choisissez le type de compte (client ou agence).")
    contacts, _ = import_contact_data(tiers)
    optional_fields = [field for field, value in contacts.items() if not value]
    client = Client(
        nom=tiers.nom,
        email=contacts["email"],
        telephone=contacts["telephone"],
        adresse=tiers.adresse,
        type_entite=type_entite,
        actif=True,
    )
    try:
        client.full_clean(exclude=["reference", *optional_fields])
    except ValidationError:
        raise DolibarrError("Le nom du tiers Dolibarr est invalide pour la création du compte.") from None
    return client


def log(user, action, success, detail="", remote_id=None, client_id=None):
    JournalDolibarr.objects.create(utilisateur=user, action=action, succes=success,
                                  detail=detail[:250], dolibarr_id=remote_id, client_id_local=client_id)


def corriger(fiche, tiers):
    """Ne copier que les coordonnées renseignées, sans toucher au compte portail."""
    champs = ["telephone", "email", "adresse"]
    if not isinstance(fiche, Client):
        champs.extend(["ville", "rccm", "ifu"])
    changements = {}
    for champ in champs:
        valeur = getattr(tiers, champ)
        if valeur and valeur != getattr(fiche, champ):
            try:
                changements[champ] = fiche._meta.get_field(champ).clean(valeur, fiche)
            except ValidationError:
                raise DolibarrError(f"Champ {champ} invalide pour {fiche.nom}. Vérifiez Dolibarr.") from None
    if changements:
        for champ, valeur in changements.items():
            setattr(fiche, champ, valeur)
        with suppress_client_user_sync():
            fiche.save(update_fields=list(changements))
    return ", ".join(changements)


@transaction.atomic
def apply(config, tiers, user, action, local_id=None, type_entite=None):
    # UPDATE (pas SELECT FOR UPDATE seul) : fonctionne aussi avec SQLite.
    if not VerrouDolibarr.objects.filter(pk=1).update(compteur=F("compteur") + 1):
        raise DolibarrError("Migration du verrou manquante. Exécutez migrate.")
    link = ClientDolibarr.objects.select_related("client").filter(
        source=config.source, dolibarr_id=tiers.id
    ).first()
    if not tiers.actif:
        raise DolibarrError("Le tiers doit être actif dans Dolibarr.")
    if action == "refresh" or (action == "link" and link and link.client_id == local_id):
        if not link or link.client_id != local_id:
            raise DolibarrError("La liaison a changé. Rechargez la fiche.")
        client = link.client
        fields = corriger(client, tiers)
        link.code_client = tiers.code[:128]
        link.save(update_fields=["code_client", "updated_at"])
        log(user, action, True, "Champs corrigés : " + (fields or "aucun"),
            tiers.id, client.pk)
        return client
    if link:
        raise DolibarrError("Ce tiers est déjà lié à un compte GestionIntegral.")
    if action == "import":
        if candidates(tiers, local_clients()):
            raise DolibarrError("Import bloqué : un compte similaire existe. Examinez les suggestions et rapprochez le compte.")
        client = import_values(tiers, type_entite)
        with suppress_client_user_sync():
            client.save()
    elif action == "link":
        client = Client.objects.filter(pk=local_id).exclude(reference="CLI-INTEGRAL").first()
        if not client:
            raise DolibarrError("Compte local introuvable ou réservé aux campagnes internes.")
        if ClientDolibarr.objects.filter(client=client).exists():
            raise DolibarrError("Ce compte est déjà lié à un tiers ou à une autre instance.")
        fields = corriger(client, tiers)
    else:
        raise DolibarrError("Action inconnue.")
    ClientDolibarr.objects.create(client=client, source=config.source,
                                  dolibarr_id=tiers.id, code_client=tiers.code[:128])
    log(user, action, True, "Compte créé et lié" if action == "import" else "Compte lié, champs corrigés : " + (fields or "aucun"),
        tiers.id, client.pk)
    return client
