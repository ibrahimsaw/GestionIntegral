"""Import de quatre demandes ? partir des onglets 2026 et des faces libres."""
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'geoad.settings')
import django
django.setup()
from datetime import date
from django.db import transaction
from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau

REQUESTS = [
    {
        'client': 'ZENITH', 'campaign': 'Zenith - 2 panneaux g?ants (janvier-mai 2026)',
        'start': date(2026, 1, 1), 'end': date(2026, 5, 31),
        'faces': [('G-OUA-003', 'C'), ('G-OUA-006', 'A')],
        'note': 'Les deux faces sont list?es dans l?onglet Zenith Com pour janvier et disponibles dans la base du 1er janvier au 31 mai. Tarif non communiqu?.',
        'message': 'Demande Zenith : 2 faces de panneaux g?ants ? Ouagadougou, dur?e 5 mois ? partir de janvier 2026. Tarif non communiqu?.',
    },
    {
        'client': 'MCK', 'campaign': 'MCK - panneau statique (ao?t-novembre 2026)',
        'start': date(2026, 8, 1), 'end': date(2026, 11, 30),
        'faces': [('OUA-062', 'A')],
        'note': 'L?onglet MCK liste une face OUA-062 A sur ao?t-novembre; cette face est disponible dans la base sur toute la p?riode. La quantit? 1 est reprise du classeur. Tarif non communiqu?.',
        'message': 'Demande MCK : 1 face de panneau statique 12 m? ? Ouagadougou, dur?e 4 mois ? partir d?ao?t 2026. Tarif non communiqu?.',
    },
    {
        'client': 'Sapec', 'campaign': 'SAPEC - campagne Joram Com (12 mois 2026)',
        'start': date(2026, 1, 1), 'end': date(2026, 12, 31),
        'faces': [('OUA-036', 'A')],
        'note': 'La demande est rattach?e au compte SAPEC; Joram Com est indiqu? comme annonceur b?n?ficiaire. L?onglet Joram Com ne liste qu?une face statique 12 m? cod?e (OUA-036 A), libre dans la base sur l?ann?e. Les 13 autres faces demand?es ne sont pas pr?sentes dans cette liste et ne sont pas remplac?es par des faces d?un autre onglet. Tarif non communiqu?.',
        'message': 'Demande SAPEC pour son client Joram Com : 14 faces statiques 12 m? ? Ouagadougou pendant 12 mois en 2026. Tarif non communiqu?.',
    },
]

with transaction.atomic():
    for item in REQUESTS:
        client = Client.objects.get(nom__iexact=item['client'])
        faces = [FacePanneau.objects.select_related('support').get(support__code=code, label=label) for code, label in item['faces']]
        current = DemandeReservation.objects.filter(client=client, nom_campagne=item['campaign']).first()
        verifier_faces_parc_demande(DemandeReservation(pk=current.pk if current else None), item['start'], item['end'], faces)
        demand = current or DemandeReservation()
        values = {
            'client': client,
            'type_client': DemandeReservation.TYPE_CLIENT_EXISTANT,
            'reference_client_saisie': client.reference,
            'statut': DemandeReservation.STATUT_EN_COURS,
            'nom_contact': client.nom,
            'societe': client.nom,
            'email': client.email or '',
            'telephone': client.telephone or '',
            'accepte_contact': False,
            'nom_campagne': item['campaign'],
            'date_debut_souhaitee': item['start'],
            'date_fin_souhaitee': item['end'],
            'message': item['message'],
            'notes_staff': item['note'],
            'tarif_mensuel_demande': True,
            'prix_faces_par_format': {},
            'frais_faces_par_format': {},
        }
        for field, value in values.items():
            setattr(demand, field, value)
        demand.full_clean(exclude=['email', 'telephone'])
        demand.save()
        demand.faces_souhaitees.set(faces)
        demand.supports_souhaites.set({face.support_id for face in faces})
        print(f'{demand.reference} | {item["campaign"]} | {len(faces)} face(s)')

    # Pasteur Germain n?a pas de compte client. Enregistrer la demande avec le nom fourni,
    # sans cr?er de fiche Client ni inventer de coordonn?es.
    item = {
        'campaign': 'Pasteur Germain - panneau statique (11 juin - 10 octobre 2026)',
        'start': date(2026, 6, 11), 'end': date(2026, 10, 10),
        'face': ('OUA-040', 'B'),
    }
    clientless = DemandeReservation.objects.filter(client__isnull=True, societe='Pasteur Germain', nom_campagne=item['campaign']).first()
    face = FacePanneau.objects.select_related('support').get(support__code=item['face'][0], label=item['face'][1])
    verifier_faces_parc_demande(DemandeReservation(pk=clientless.pk if clientless else None), item['start'], item['end'], [face])
    demand = clientless or DemandeReservation()
    values = {
        'client': None,
        'type_client': DemandeReservation.TYPE_CLIENT_NOUVEAU,
        'reference_client_saisie': '',
        'statut': DemandeReservation.STATUT_EN_COURS,
        'nom_contact': 'Non renseign?',
        'societe': 'Pasteur Germain',
        'email': '',
        'telephone': '',
        'accepte_contact': False,
        'nom_campagne': item['campaign'],
        'date_debut_souhaitee': item['start'],
        'date_fin_souhaitee': item['end'],
        'message': 'Demande Pasteur Germain : 1 face de panneau statique 12 m? ? Ouagadougou, ? partir du 11 juin 2026 pour 4 mois. Tarif non communiqu?.',
        'notes_staff': 'Le nom Pasteur Germain ne correspond ? aucune fiche Client en base. Demande laiss?e non rattach?e; aucun contact ni code client n?a ?t? invent?. Face OUA-040 B list?e dans l?onglet Pasteur Germain et disponible dans la base pour la p?riode. Interpr?tation de 4 mois : du 11 juin au 10 octobre 2026.',
        'tarif_mensuel_demande': True,
        'prix_faces_par_format': {},
        'frais_faces_par_format': {},
    }
    for field, value in values.items():
        setattr(demand, field, value)
    demand.full_clean(exclude=['email', 'telephone'])
    demand.save()
    demand.faces_souhaitees.set([face])
    demand.supports_souhaites.set([face.support_id])
    print(f'{demand.reference} | {item["campaign"]} | 1 face')
