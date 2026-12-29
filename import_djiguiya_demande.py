"""Import d'une demande Djiguiya à partir du devis fourni."""

from datetime import date

from django.db import transaction

from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau


with transaction.atomic():
    client = Client.objects.filter(nom__iexact='Djiguiya').first()
    if client is None:
        client = Client.objects.create(nom='Djiguiya')

    nom_campagne = 'Djiguiya - panneau statique 12 m² (2 mars 2026)'
    debut = date(2026, 3, 2)
    fin = date(2026, 4, 1)
    face = FacePanneau.objects.select_related('support').get(
        support__code='OUA-041', label='B',
    )

    demande = DemandeReservation.objects.filter(
        client=client, nom_campagne=nom_campagne,
    ).first()
    verifier_faces_parc_demande(
        DemandeReservation(pk=demande.pk if demande else None), debut, fin, [face],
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
            'Location d’un panneau statique 12 m² à Ouagadougou pendant 1 mois, du 2 mars au 1er avril 2026. '
            'Tarif : 60 000 FCFA par face et par mois. Nombre de faces : 1. '
            'Total location : 60 000 FCFA.'
        ),
        'notes_staff': (
            '02/03/2026 interprété comme date de début. Face OUA-041 B retenue car le classeur '
            'l’associe à Djiguiya et elle est libre dans la base du 02/03/2026 au 01/04/2026. '
            'Le classeur marque cette face occupée par Djiguiya en novembre-décembre, pas en mars.'
        ),
        'tarif_mensuel_demande': True,
        'prix_faces_par_format': {'ville:["Ouagadougou","4x3"]': '60000'},
        'frais_faces_par_format': {},
    }
    for champ, valeur in valeurs.items():
        setattr(demande, champ, valeur)
    demande.full_clean(exclude=['email', 'telephone'])
    demande.save()
    demande.faces_souhaitees.set([face])
    print(f'{demande.reference} · 1 face · 2026-03-02 - 2026-04-01')
