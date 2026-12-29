"""Import d'une demande Ghandour pour l'année 2026."""

from datetime import date

from django.db import transaction

from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau


FACES = [
    # Faces Ouagadougou de la feuille Ghandour, libres dans l'application.
    ('OUA-006', 'A'), ('OUA-020', 'A'), ('OUA-029', 'A'), ('OUA-034', 'B'),
    ('OUA-048', 'A'), ('OUA-053', 'B'), ('OUA-057', 'A'), ('OUA-071', 'A'),
    ('OUA-077', 'A'), ('OUA-089', 'B'), ('OUA-093', 'A'), ('OUA-104', 'A'),
    ('OUA-112', 'A'), ('OUA-113', 'A'), ('OUA-131', 'B'), ('OUA-137', 'A'),
    ('OUA-147', 'B'),
    # Les deux seules faces Bobo de la feuille Ghandour.
    ('BOB-020', 'B'), ('BOB-031', 'B'),
]


with transaction.atomic():
    client = Client.objects.get(nom__iexact='GHANDOUR')
    nom_campagne = 'Ghandour - panneaux statiques 12 m² (année 2026)'
    debut = date(2026, 1, 1)
    fin = date(2026, 12, 31)
    faces = [
        FacePanneau.objects.select_related('support').get(support__code=code, label=label)
        for code, label in FACES
    ]
    if len(faces) != 19 or len({face.pk for face in faces}) != 19:
        raise RuntimeError('La feuille ne fournit que 19 faces listées et disponibles dans l’application.')

    demande = DemandeReservation.objects.filter(
        client=client, nom_campagne=nom_campagne,
    ).first()
    verifier_faces_parc_demande(
        DemandeReservation(pk=demande.pk if demande else None), debut, fin, faces,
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
        'accepte_contact': False,
        'nom_campagne': nom_campagne,
        'date_debut_souhaitee': debut,
        'date_fin_souhaitee': fin,
        'message': (
            'Demande de location de panneaux statiques 12 m² pendant 12 mois en 2026. '
            'La source demande 20 faces à Ouagadougou et 5 à Bobo-Dioulasso ; seules 17 faces Ouagadougou '
            'et 2 faces Bobo listées et disponibles ont été associées à ce dossier. Tarif non indiqué.'
        ),
        'notes_staff': (
            'Les 7 faces ajoutées précédemment hors de la liste Ghandour ont été retirées. Les trois faces '
            'Ouagadougou OUA-002 A, OUA-007 A et OUA-023 B de la feuille sont indisponibles dans la base '
            'sur toute la période annuelle ; trois autres lignes Ouagadougou sont sans code dans la feuille. '
            'La feuille Ghandour ne liste que deux faces Bobo, et ne permet donc pas d’identifier les trois '
            'faces Bobo supplémentaires demandées.'
        ),
        'tarif_mensuel_demande': True,
        'prix_faces_par_format': {},
        'frais_faces_par_format': {},
    }
    for champ, valeur in valeurs.items():
        setattr(demande, champ, valeur)
    demande.full_clean(exclude=['email', 'telephone'])
    demande.save()
    demande.faces_souhaitees.set(faces)
    print(f'{demande.reference} · {len(faces)} faces listées · 2026-01-01 - 2026-12-31')
