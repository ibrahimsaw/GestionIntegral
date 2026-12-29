"""Mise ? jour de DEM-2026-292661 avec les lignes et faces Vista du devis."""
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'geoad.settings')
import django
django.setup()
from datetime import date, datetime, time as dt_time
from django.utils import timezone
from django.db import transaction
from campaigns.models import DemandeReservation, ReservationLigne
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau

REF = 'DEM-2026-292661'
DATE_DEBUT = date(2026, 11, 15)
DATE_FIN = date(2027, 1, 13)
FACES_12M2 = [
    ('OUA-006', 'B'), ('OUA-029', 'B'), ('OUA-032', 'B'), ('OUA-039', 'A'),
    ('OUA-126', 'B'), ('OUA-129', 'A'), ('OUA-139', 'B'), ('OUA-148', 'B'),
]
FACES_24M2 = [
    ('G-OUA-024', 'A'),  # Jardin du 08 mars, 4 x 5 m
    ('G-OUA-025', 'A'),  # Station P?trofa Cissin, 4 x 5 m
    ('G-OUA-012', 'A'),  # Gounghin, 7 x 3 m
    ('G-OUA-013', 'B'),  # Route de P? / camp Babasy, 8 x 3 m
]
FACES_GEANTES_LIBRES = [('G-OUA-006', 'A'), ('G-OUA-009', 'A')]

with transaction.atomic():
    demande = DemandeReservation.objects.select_for_update().get(reference=REF)
    reservation = demande.reservation
    if not reservation:
        raise RuntimeError(f'{REF} ne poss?de pas de r?servation li?e.')
    def get_faces(codes):
        return [FacePanneau.objects.select_related('support').get(support__code=code, label=label) for code, label in codes]
    existantes = list(reservation.lignes.select_related('face', 'support').order_by('support__code', 'face__label'))
    sucette_faces = [ligne.face for ligne in existantes if ligne.face and ligne.support.format == '1x2']
    if len(sucette_faces) != 10:
        raise RuntimeError(f'La r?servation contient {len(sucette_faces)} faces sucette, au lieu des 10 attendues.')
    nouvelles = get_faces(FACES_12M2 + FACES_24M2 + FACES_GEANTES_LIBRES)
    all_faces = sucette_faces + nouvelles
    if len(all_faces) != 24 or len({f.pk for f in all_faces}) != 24:
        raise RuntimeError('S?lection Vista incorrecte ou face r?p?t?e.')
    verifier_faces_parc_demande(
        demande, DATE_DEBUT, DATE_FIN, nouvelles,
        exclude_reservation_ids=(reservation.pk,),
    )

    prix = {
        'ville:["Ouagadougou","1x2"]': '20000',
        'ville:["Ouagadougou","4x3"]': '60000',
        'ville:["Ouagadougou","4x5"]': '200000',
        'ville:["Ouagadougou","7x3"]': '200000',
        'ville:["Ouagadougou","8x3"]': '200000',
        'ville:["Ouagadougou","8x5"]': '800000',
        'ville:["Ouagadougou","10x4"]': '800000',
    }
    frais = {
        'ville:["Ouagadougou","parc:1x2"]': {'prix_affichage': '10000'},
        'ville:["Ouagadougou","parc:4x3"]': {
            'prix_affichage': '0', 'prix_impression': '0',
            'impressions': [{'type': 'vinyle', 'quantite': 9, 'prix': '75000'}],
        },
        'ville:["Ouagadougou","parc:4x5"]': {
            'prix_affichage': '0', 'prix_impression': '0',
            'impressions': [{'type': 'vinyle', 'quantite': 4, 'prix': '150000'}],
        },
    }
    message = (
        'Devis Vista Assurance, p?riode du 15/11/2026 au 13/01/2027. '
        'Location 12 m? : 8 faces ? 60 000 FCFA/mois, 480 000 FCFA/mois, 2 mois. '
        'Impression vinyle 12 m? : 9 ? 75 000 = 675 000 FCFA. '
        'Sucettes : 10 faces ? 20 000 FCFA/mois, 200 000 FCFA/mois, 2 mois ; '
        'impression et pose : 10 ? 10 000 = 100 000 FCFA. '
        'Supports d?crits 24 m? : 4 faces ? 200 000 FCFA/mois, 800 000 FCFA/mois, 2 mois ; '
        'impression vinyle : 4 ? 150 000 = 600 000 FCFA. '
        'G?ants 40 m? : 3 faces demand?es ? 800 000 FCFA/mois, 2 400 000 FCFA/mois, 2 mois ; '
        'le tarif de l?impression sur b?che n?est pas renseign?. TVA indiqu?e : 18 %. '
        'Modalit? de paiement indiqu?e : 75 % ? la commande, solde en milieu de campagne.'
    )
    notes = (
        'Mise ? jour ? partir du devis Vista et de l?onglet Vista Assurances du classeur. '
        'Faces 12 m? retenues : OUA-006 B, OUA-029 B, OUA-032 B, OUA-039 A, OUA-126 B, '
        'OUA-129 A, OUA-139 B, OUA-148 B. Les 10 sucettes d?j? li?es ? la r?servation sont conserv?es. '
        'Faces des 4 emplacements 24 m? retenues : G-OUA-024 A (4x5), G-OUA-025 A (4x5), '
        'G-OUA-012 A (7x3), G-OUA-013 B (8x3). Deux faces g?antes disponibles parmi les emplacements list?s : '
        'G-OUA-006 A (patte d?oie) et G-OUA-009 A (Boinsyaar?). G-OUA-003 A (Thomas Sankara) est occup?e '
        'sur la p?riode et n?a pas ?t? remplac?e par une face hors liste : la demande de 3 g?ants est donc '
        'satisfaite ? 2 faces pour l?instant. Les quatre formats d?crits comme 24 m? ont des dimensions '
        'de 4x5, 4x5, 7x3 et 8x3 dans la liste. Le devis demande 9 impressions 12 m? pour 8 locations. '
        'Montant connu calcul? sur les faces affect?es et les impressions chiffr?es : 7 535 000 FCFA hors TVA '
        'et hors impression sur b?che, sous r?serve du traitement commercial du g?ant manquant.'
    )
    demande.date_debut_souhaitee = DATE_DEBUT
    demande.date_fin_souhaitee = DATE_FIN
    demande.nom_campagne = 'Vista Assurance - campagne multi-formats (15 novembre 2026 - 13 janvier 2027)'
    demande.message = message
    demande.notes_staff = notes
    demande.tarif_mensuel_demande = True
    demande.prix_faces_par_format = prix
    demande.frais_faces_par_format = frais
    demande.faces_souhaitees.set(all_faces)
    demande.supports_souhaites.set({face.support_id for face in all_faces})
    demande.save()

    reservation.date_debut = timezone.make_aware(datetime.combine(DATE_DEBUT, dt_time.min))
    reservation.date_fin = timezone.make_aware(datetime.combine(DATE_FIN, dt_time.max))
    reservation.prix_faces_par_format = prix
    reservation.frais_faces_par_format = frais
    reservation.tarif_faces_par_periode = False
    reservation.notes = f'Mise ? jour depuis {REF}. Deux faces g?antes affect?es; une troisi?me reste indisponible. TVA 18% selon devis.'
    reservation.save()
    for face in nouvelles:
        ReservationLigne.objects.get_or_create(
            reservation=reservation, face=face,
            defaults={'support': face.support},
        )
    print(f'{REF} | {reservation.reference} | {len(all_faces)} faces | {reservation.montant_total()} FCFA hors TVA')

