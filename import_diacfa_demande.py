"""Import du devis DIACFA 12 m², janvier-juin 2026."""

from datetime import date

from django.db import transaction

from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau


with transaction.atomic():
    client = Client.objects.get(nom='DIACFA')
    nom_campagne = 'DIACFA - panneaux statiques 4x3 m (janvier-juin 2026)'
    debut = date(2026, 1, 1)
    fin = date(2026, 6, 30)
    codes_faces = [('OUA-040', 'A'), ('OUA-053', 'A'), ('OUA-066', 'A')]
    faces = [
        FacePanneau.objects.select_related('support').get(support__code=code, label=label)
        for code, label in codes_faces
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
        'nom_contact': client.nom,
        'societe': client.nom,
        'email': client.email,
        'telephone': client.telephone,
        'accepte_contact': False,
        'nom_campagne': nom_campagne,
        'date_debut_souhaitee': debut,
        'date_fin_souhaitee': fin,
        'message': (
            'Location de 3 panneaux statiques 4 x 3 m à Ouagadougou pendant 6 mois, '
            'du 1er janvier au 30 juin 2026. Tarif : 65 000 FCFA par face et par mois ; '
            'total mensuel : 195 000 FCFA ; total location : 1 170 000 FCFA. TVA indiquée au devis : 18 %.'
        ),
        'notes_staff': (
            'Import du devis DIACFA et du classeur Faces_par_client_et_par_type_2026.xlsx. '
            'Faces retenues : OUA-040 A, OUA-053 A et OUA-066 A. Le classeur montre OUA-066 A à partir '
            'de février ; cette face a aussi été contrôlée disponible dans la base pour toute la période.'
        ),
        'tarif_mensuel_demande': True,
        'prix_faces_par_format': {'ville:["Ouagadougou","4x3"]': '65000'},
        'frais_faces_par_format': {},
    }
    for champ, valeur in valeurs.items():
        setattr(demande, champ, valeur)
    demande.full_clean()
    demande.save()
    demande.faces_souhaitees.set(faces)
    print(f'{demande.reference} · 3 faces · 2026-01-01 - 2026-06-30')
