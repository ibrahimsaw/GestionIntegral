"""Import de la proposition Havas Media datée du 29 juillet 2024."""

from datetime import date

from django.db import transaction

from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau


with transaction.atomic():
    client = Client.objects.get(nom__iexact='Havas Media')
    client.adresse = (
        "Succursale de Havas Media Côte D'Ivoire SA / RCCM : BF OUA 2011 B 1400 / IFU : 00032657B / "
        'Division fiscale : DME-C5 / Régime fiscal : Réel normal / rue de l’Intégrité, zone ZACA / '
        '01 BP 379 Ouaga 01 / Secteur 04, section 019AW, lot 10, parcelle 05 / 25300189 Burkina Faso'
    )
    note_code = 'Code client Dolibarr : CU1902-0101.'
    if note_code not in client.notes:
        client.notes = f'{client.notes}\n{note_code}'.strip()
    client.save(update_fields=['adresse', 'notes'])

    nom_campagne = 'Havas Media - panneaux statiques 12 m² (juillet 2024)'
    debut = date(2024, 7, 29)
    fin = date(2024, 8, 28)
    faces = [
        FacePanneau.objects.select_related('support').get(support__code=code, label=label)
        for code, label in [
            ('OUA-001', 'A'), ('OUA-002', 'A'), ('OUA-003', 'A'), ('OUA-004', 'A'),
        ]
    ]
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
        'nom_contact': client.contact_nom or client.nom,
        'societe': client.nom,
        'email': client.email or '',
        'telephone': client.telephone or '',
        'accepte_contact': False,
        'nom_campagne': nom_campagne,
        'date_debut_souhaitee': debut,
        'date_fin_souhaitee': fin,
        'message': (
            'Location de 4 faces de panneaux statiques 12 m² à Ouagadougou pendant 1 mois, '
            'du 29 juillet au 28 août 2024. Tarif : 55 000 FCFA par face et par mois, '
            'soit 220 000 FCFA au total.'
        ),
        'notes_staff': (
            'Proposition Havas Media, code client Dolibarr CU1902-0101. Le devis précise le début '
            'au 29/07/2024 ; fin fixée au 28/08/2024 pour une période d’un mois. Les quatre faces '
            '12 m² ont été choisies à Ouagadougou et vérifiées libres dans la base.'
        ),
        'tarif_mensuel_demande': True,
        'prix_faces_par_format': {'ville:["Ouagadougou","4x3"]': '55000'},
        'frais_faces_par_format': {},
    }
    for champ, valeur in valeurs.items():
        setattr(demande, champ, valeur)
    demande.full_clean(exclude=['email', 'telephone'])
    demande.save()
    demande.faces_souhaitees.set(faces)
    print(f'{demande.reference} · 4 faces · 2024-07-29 - 2024-08-28')
