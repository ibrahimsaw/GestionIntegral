"""Import des demandes Hollantex, Luno, Havas Media et Med'Advert."""

from datetime import date

from django.db import transaction

from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau


def tarif(ville, code):
    return f'ville:["{ville}","{code}"]'


DEMANDES = [
    {
        'client': 'HOLLANTEX',
        'nom_campagne': 'Hollantex - panneau statique 12 m² (année 2026)',
        'debut': date(2026, 1, 1), 'fin': date(2026, 12, 31),
        'faces': [('OUA-062', 'B')],
        'prix_faces_par_format': {},
        'frais_faces_par_format': {},
        'message': 'Location d’une face de panneau statique 12 m² à Ouagadougou pendant 12 mois en 2026. Tarif non communiqué.',
        'notes_staff': 'Période annuelle déduite de l’année du classeur 2026. Face OUA-062 B listée pour Hollantex et libre dans la base sur la période. Le classeur montre aussi OUA-061 B sur certains mois.',
    },
    {
        'client': 'Luno Sarl',
        'nom_campagne': 'Luno - panneau statique 12 m² (septembre 2026-août 2027)',
        'debut': date(2026, 9, 1), 'fin': date(2027, 8, 31),
        'faces': [('OUA-022', 'B')],
        'prix_faces_par_format': {tarif('Ouagadougou', '4x3'): '60000'},
        'frais_faces_par_format': {
            tarif('Ouagadougou', 'parc:4x3'): {
                'prix_affichage': '0', 'prix_impression': '0', 'impressions': [],
            },
        },
        'message': 'Location d’une face de panneau statique 12 m² à Ouagadougou du 1er septembre 2026 au 31 août 2027. Tarif : 60 000 FCFA par mois, soit 720 000 FCFA pour 12 mois. Pose offerte à Ouagadougou.',
        'notes_staff': 'Face OUA-022 B identifiée sur la feuille Luno ; vérifiée libre dans la base pour toute la période.',
    },
    {
        'client': 'Havas Media',
        'nom_campagne': 'Havas Media - panneau géant 48 m² (janvier-février 2026)',
        'debut': date(2026, 1, 1), 'fin': date(2026, 2, 28),
        'faces': [('G-OUA-001', 'A')],
        'prix_faces_par_format': {tarif('Ouagadougou', '12x4'): '800000'},
        'frais_faces_par_format': {},
        'message': 'Location d’une face de panneau géant 48 m² à Ouagadougou pendant 2 mois, janvier-février 2026. Tarif : 800 000 FCFA par mois, soit 1 600 000 FCFA.',
        'notes_staff': 'La feuille Havas Media identifie G-OUA-001 face A en janvier-février ; face vérifiée libre dans la base sur la période.',
    },
    {
        'client': "Med'Advert",
        'nom_campagne': "Med'Advert - panneau géant Boincé Yaar (avril 2026-avril 2027)",
        'debut': date(2026, 4, 15), 'fin': date(2027, 4, 14),
        'faces': [('G-OUA-009', 'B')],
        'prix_faces_par_format': {tarif('Ouagadougou', '10x4'): '650000'},
        'frais_faces_par_format': {
            tarif('Ouagadougou', 'parc:10x4'): {
                'prix_affichage': '50000', 'prix_impression': '0', 'impressions': [],
            },
        },
        'message': "Location d’une face de panneau géant à Boincé Yaar, Ouagadougou, du 15 avril 2026 au 14 avril 2027 (12 mois), à 650 000 FCFA par mois, soit 7 800 000 FCFA. Pose bâche : 50 000 FCFA. TVA indiquée au devis : 18 %. Règlement : 75 % à la commande, 25 % en milieu de campagne.",
        'notes_staff': "G-OUA-009 face B correspond au panneau de Boincé Yaar listé pour Med'Advert ; face vérifiée libre dans la base sur la période.",
    },
]


with transaction.atomic():
    for donnees in DEMANDES:
        client = Client.objects.filter(nom__iexact=donnees['client']).first()
        if client is None:
            client = Client.objects.create(nom=donnees['client'])

        faces = [
            FacePanneau.objects.select_related('support').get(support__code=code, label=label)
            for code, label in donnees['faces']
        ]
        demande = DemandeReservation.objects.filter(
            client=client, nom_campagne=donnees['nom_campagne'],
        ).first()
        verifier_faces_parc_demande(
            DemandeReservation(pk=demande.pk if demande else None),
            donnees['debut'], donnees['fin'], faces,
        )

        demande = demande or DemandeReservation()
        valeurs = {
            'client': client,
            'type_client': DemandeReservation.TYPE_CLIENT_EXISTANT,
            'reference_client_saisie': client.reference,
            'statut': DemandeReservation.STATUT_EN_COURS,
            'nom_contact': client.nom,
            'societe': client.nom,
            'email': client.email or '',
            'telephone': client.telephone or '',
            'accepte_contact': bool(client.email or client.telephone),
            'nom_campagne': donnees['nom_campagne'],
            'date_debut_souhaitee': donnees['debut'],
            'date_fin_souhaitee': donnees['fin'],
            'message': donnees['message'],
            'notes_staff': donnees['notes_staff'],
            'tarif_mensuel_demande': True,
            'prix_faces_par_format': donnees['prix_faces_par_format'],
            'frais_faces_par_format': donnees['frais_faces_par_format'],
        }
        for champ, valeur in valeurs.items():
            setattr(demande, champ, valeur)
        demande.full_clean(exclude=['email', 'telephone'])
        demande.save()
        demande.faces_souhaitees.set(faces)
        print(f'{demande.reference} · {client.nom} · {demande.date_debut_souhaitee} - {demande.date_fin_souhaitee}')
