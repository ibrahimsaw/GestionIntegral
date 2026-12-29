"""Import des trois demandes Classic Com issues du devis 2026.

Lancement :
python manage.py shell -c "exec(open('import_classic_com_demandes.py', encoding='utf-8').read())"
"""

from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction

from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau


def tarif(ville, code):
    return f'ville:["{ville}","{code}"]'


DEMANDES = [
    {
        'reference_existante': 'DEM-2026-5D419A',
        'nom_campagne': 'Classic Com - géants et Boincé Yaar (janvier-mars 2026)',
        'debut': date(2026, 1, 1),
        'fin': date(2026, 3, 31),
        'faces': [
            ('G-OUA-011', 'A'),  # Tanghin, 48 m²
            ('G-OUA-004', 'B'),  # Ambassade des USA, 48 m²
            ('G-OUA-003', 'C'),  # Pédiatrie, 40 m²
            ('G-OUA-005', 'B'),  # Cissin, panneau géant
            ('G-OUA-022', 'A'),  # Boincé Yaar, 17,5 m² (devis : 20 m²)
        ],
        'prix_faces_par_format': {
            tarif('Ouagadougou', '12x4'): '350000',
            tarif('Ouagadougou', '8x5'): '350000',
            tarif('Ouagadougou', '12x5'): '400000',
            tarif('Ouagadougou', '3.5x5'): '125000',
        },
        'message': (
            'Devis Classic Com : Tanghin (48 m²), Ambassade des USA (48 m²) et Pédiatrie (40 m²), '
            '3 faces à 350 000 FCFA/mois pendant 3 mois ; Cissin, 1 face à 400 000 FCFA/mois pendant '
            '3 mois ; Boincé Yaar, 1 face au format inventorié 3,5 x 5 m (17,5 m²), rapproché du '
            '20 m² du devis, à 125 000 FCFA/mois pendant 3 mois. Total mensuel calculé : 1 575 000 FCFA ; '
            'total sur 3 mois : 4 725 000 FCFA.'
        ),
    },
    {
        'reference_existante': 'DEM-2026-508C9E',
        'nom_campagne': 'Classic Com - géants, sucette et panneaux 8x3 (avril 2026)',
        'debut': date(2026, 4, 1),
        'fin': date(2026, 4, 30),
        'faces': [
            ('G-OUA-003', 'A'),  # Pédiatrie
            ('G-OUA-011', 'B'),  # Tanghin Chiffra
            ('G-OUA-025', 'A'),  # Sucette géante, Petrofa Cissin
            ('G-OUA-013', 'B'),  # Camp Babassi, 8 x 3 m
            ('G-OUA-019', 'A'),  # Avenue de la Dignité, 8 x 3 m
        ],
        'prix_faces_par_format': {
            tarif('Ouagadougou', '8x5'): '350000',
            tarif('Ouagadougou', '12x4'): '350000',
            tarif('Ouagadougou', '4x5'): '125000',
        },
        'message': (
            'Devis Classic Com : Pédiatrie et Tanghin Chiffra, 2 faces à 350 000 FCFA/mois ; '
            'sucette géante Petrofa Cissin, 1 face à 125 000 FCFA/mois ; camp Babassi et avenue de la '
            'Dignité, 2 panneaux 8 x 3 m. Le devis fourni ne précise pas le prix des deux panneaux 8 x 3 m.'
        ),
    },
    {
        'reference_existante': 'DEM-2026-D1139C',
        'nom_campagne': 'Classic Com - géants, Pont Cissin et sucette (novembre 2026-janvier 2027)',
        'debut': date(2026, 11, 1),
        'fin': date(2027, 1, 31),
        'faces': [
            ('G-OUA-003', 'B'),  # Pédiatrie, 40 m²
            ('G-OUA-011', 'A'),  # Tanghin Chiffra, 48 m²
            ('G-OUA-005', 'A'),  # Pont Cissin, 60 m²
            ('G-OUA-025', 'A'),  # Sucette géante, Petrofa Cissin
        ],
        'prix_faces_par_format': {
            tarif('Ouagadougou', '8x5'): '350000',
            tarif('Ouagadougou', '12x4'): '350000',
            tarif('Ouagadougou', '12x5'): '400000',
            tarif('Ouagadougou', '4x5'): '125000',
        },
        'frais_faces_par_format': {
            tarif('Ouagadougou', 'parc:8x5'): {
                'prix_affichage': '50000', 'prix_impression': '0', 'impressions': [],
            },
            tarif('Ouagadougou', 'parc:12x4'): {
                'prix_affichage': '50000', 'prix_impression': '0', 'impressions': [],
            },
            tarif('Ouagadougou', 'parc:12x5'): {
                'prix_affichage': '50000', 'prix_impression': '0', 'impressions': [],
            },
        },
        'message': (
            'Devis Classic Com : Pédiatrie et Tanghin Chiffra, 2 faces à 350 000 FCFA/mois pendant 3 mois ; '
            'Pont Cissin, 1 face à 400 000 FCFA/mois pendant 3 mois ; sucette géante Petrofa Cissin, '
            '1 face à 125 000 FCFA/mois pendant 3 mois. Pose affiche des 3 panneaux géants : '
            '50 000 FCFA par face, soit 150 000 FCFA ; la ligne distincte « pose affiche 24 m² » n’a pas de prix.'
        ),
    },
]


with transaction.atomic():
    client = Client.objects.get(nom='Classic Communication')
    source_contact = DemandeReservation.objects.filter(client=client).order_by('-pk').first()
    if not source_contact:
        raise RuntimeError('Aucune fiche de contact existante pour Classic Communication.')

    for donnees in DEMANDES:
        existante = DemandeReservation.objects.filter(
            reference=donnees['reference_existante'], client=client,
        ).first()
        if existante is None:
            existante = DemandeReservation.objects.filter(
                client=client,
                nom_campagne=donnees['nom_campagne'],
                date_debut_souhaitee=donnees['debut'],
                date_fin_souhaitee=donnees['fin'],
            ).first()

        faces = [
            FacePanneau.objects.select_related('support').get(support__code=code, label=label)
            for code, label in donnees['faces']
        ]
        verifier_faces_parc_demande(
            DemandeReservation(pk=existante.pk if existante else None),
            donnees['debut'], donnees['fin'], faces,
        )

        demande = existante or DemandeReservation()
        valeurs = {
            'client': client,
            'type_client': DemandeReservation.TYPE_CLIENT_EXISTANT,
            'reference_client_saisie': client.reference,
            'statut': DemandeReservation.STATUT_EN_COURS,
            'nom_contact': source_contact.nom_contact or client.nom,
            'societe': client.nom,
            'email': source_contact.email or client.email,
            'telephone': source_contact.telephone or client.telephone,
            'whatsapp': source_contact.whatsapp,
            'fonction_contact': source_contact.fonction_contact,
            'accepte_contact': source_contact.accepte_contact,
            'nom_campagne': donnees['nom_campagne'],
            'date_debut_souhaitee': donnees['debut'],
            'date_fin_souhaitee': donnees['fin'],
            'message': donnees['message'],
            'notes_staff': (
                'Import du devis Classic Com et du classeur Faces_par_client_et_par_type_2026.xlsx. '
            'Période alignée sur le sommaire et chaque face a été vérifiée dans '
                'la base. Face choisie par emplacement selon le devis. Boincé Yaar est rapproché de '
                'G-OUA-022 (17,5 m²), format le plus proche du 20 m² indiqué.'
                + (
                    ' Le sommaire indique G-OUA-025 face A comme Classic Com en novembre-décembre ; '
                    'cette demande correspond à cette occupation.'
                    if donnees['reference_existante'] == 'DEM-2026-D1139C' else ''
                )
            ),
            'tarif_mensuel_demande': True,
            'prix_faces_par_format': donnees['prix_faces_par_format'],
            'frais_faces_par_format': donnees.get('frais_faces_par_format', {}),
        }
        for champ, valeur in valeurs.items():
            setattr(demande, champ, valeur)
        demande.full_clean()
        demande.save()
        demande.faces_souhaitees.set(faces)
        action = 'Mise à jour' if existante else 'Créée'
        print(
            f'{action} : {demande.reference} · {demande.date_debut_souhaitee} - '
            f'{demande.date_fin_souhaitee} · {len(faces)} faces'
        )
