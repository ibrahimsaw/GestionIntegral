"""Import des devis COGECO en utilisant le relevé des faces 2026."""

from datetime import date

from django.db import transaction

from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau


def tarif(ville, code):
    return f'ville:["{ville}","{code}"]'


DEMANDES = [
    {
        'nom_campagne': 'COGECO - panneaux statiques 12 m² (juin 2026)',
        'debut': date(2026, 6, 1),
        'fin': date(2026, 6, 30),
        'faces': [
            ('OUA-005', 'B'), ('OUA-013', 'B'), ('OUA-018', 'B'), ('OUA-031', 'B'),
            ('OUA-032', 'B'), ('OUA-041', 'B'), ('OUA-052', 'B'), ('OUA-102', 'B'),
            ('OUA-103', 'B'), ('OUA-136', 'B'),
            ('BOB-004', 'B'), ('BOB-011', 'B'), ('BOB-014', 'B'), ('BOB-015', 'B'),
            ('BOB-017', 'B'),
        ],
        'prix_faces_par_format': {
            tarif('Ouagadougou', '4x3'): '45000',
            tarif('Bobo-Dioulasso', '4x3'): '45000',
        },
        'frais_faces_par_format': {},
        'message': (
            'Location de 15 panneaux statiques 12 m² pendant 1 mois : 10 faces à Ouagadougou et '
            '5 faces à Bobo-Dioulasso, 45 000 FCFA par face et par mois, soit 675 000 FCFA. '
            'Pose affiche à Bobo mentionnée, montant non indiqué dans le devis.'
        ),
        'notes_staff': (
            'Période retenue : juin 2026, premier mois du classeur avec exactement 10 faces à '
            'Ouagadougou et 5 à Bobo-Dioulasso. Le texte indique 1 mois, mais le total imprimé de '
            '1 350 000 FCFA correspond à 2 mois ; la demande est enregistrée pour 1 mois selon le texte.'
        ),
    },
    {
        'nom_campagne': 'COGECO - panneaux statiques 12 m² (novembre-décembre 2026)',
        'debut': date(2026, 11, 1),
        'fin': date(2026, 12, 31),
        'faces': [
            ('OUA-001', 'A'), ('OUA-011', 'A'), ('OUA-015', 'B'), ('OUA-016', 'B'),
            ('OUA-025', 'B'), ('OUA-031', 'A'), ('OUA-041', 'A'), ('OUA-050', 'B'),
            ('OUA-054', 'B'), ('OUA-056', 'B'), ('OUA-058', 'B'), ('OUA-063', 'A'),
            ('OUA-078', 'A'), ('OUA-083', 'A'), ('OUA-086', 'A'), ('OUA-094', 'A'),
            ('OUA-106', 'B'), ('OUA-108', 'A'), ('OUA-119', 'B'), ('OUA-140', 'B'),
            ('BOB-003', 'B'), ('BOB-011', 'A'), ('BOB-032', 'A'), ('BOB-038', 'A'),
            ('BOB-042', 'B'),
        ],
        'prix_faces_par_format': {
            tarif('Ouagadougou', '4x3'): '45000',
            tarif('Bobo-Dioulasso', '4x3'): '45000',
        },
        'frais_faces_par_format': {
            tarif('Bobo-Dioulasso', 'parc:4x3'): {
                'prix_affichage': '12500', 'prix_impression': '0', 'impressions': [],
            },
        },
        'message': (
            'Location de 25 panneaux statiques 12 m² pendant 2 mois : 20 faces à Ouagadougou et '
            '5 faces à Bobo-Dioulasso, 45 000 FCFA par face et par mois. Total location : '
            '2 250 000 FCFA. Pose affiche à Bobo : 5 × 12 500 FCFA, soit 62 500 FCFA.'
        ),
        'notes_staff': (
            'Les 25 faces correspondent au détail COGECO de novembre-décembre 2026. La face OUA-078 B '
            'est réservée à Wave jusqu’au 30/11/2026 ; face A choisie à sa place, disponible sur toute '
            'la période. Coordonnées du client absentes de sa fiche : à compléter.'
        ),
    },
]


with transaction.atomic():
    client = Client.objects.get(nom='COGECO')
    for donnees in DEMANDES:
        faces = [
            FacePanneau.objects.select_related('support').get(support__code=code, label=label)
            for code, label in donnees['faces']
        ]
        existante = DemandeReservation.objects.filter(
            client=client,
            nom_campagne=donnees['nom_campagne'],
        ).first()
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
            'nom_contact': client.nom,
            'societe': client.nom,
            'email': client.email or '',
            'telephone': client.telephone or '',
            'accepte_contact': False,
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
        # Le devis source ne fournit ni adresse e-mail ni téléphone.
        demande.full_clean(exclude=['email', 'telephone'])
        demande.save()
        demande.faces_souhaitees.set(faces)
        print(f'{demande.reference} · {len(faces)} faces · {demande.date_debut_souhaitee} - {demande.date_fin_souhaitee}')
