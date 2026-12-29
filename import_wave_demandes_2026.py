"""Importe les devis Wave mensuels et met ? jour la p?riode septembre-novembre."""
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'geoad.settings')
import django
django.setup()
from datetime import date, datetime, time as dt_time
from django.db import transaction
from django.utils import timezone
from campaigns.models import Client, DemandeReservation, Reservation, ReservationLigne
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau
from openpyxl import load_workbook

CLIENT_NAME = 'Wave Burkina'
SHEET = load_workbook('Faces_par_client_et_par_type_2026.xlsx', data_only=True)['Wave']
OCCUPEE = chr(0x25cf)
RELAIS = chr(0x25d0)


def rows_for_month(column, start_row, end_row):
    result = []
    for row_number in range(start_row, end_row + 1):
        row = tuple(SHEET.cell(row_number, col).value for col in range(1, 17))
        code, label = row[0], row[3]
        if not code or not isinstance(code, str) or code == 'sans code':
            continue
        if row[column - 1] != OCCUPEE:
            continue
        try:
            face = FacePanneau.objects.select_related('support').get(support__code=code, label=label)
        except FacePanneau.DoesNotExist:
            continue
        result.append(face)
    return result


def category(face):
    fmt = face.support.format
    if fmt == '4x3':
        return '12m2'
    if fmt in ('6x4', '7x3', '8x3'):
        return '24m2'
    if fmt in ('8x5', '10x4'):
        return '40m2'
    if fmt == '12x4':
        return '48m2'
    return None


def select_month(start, end, column, requested):
    all_faces = rows_for_month(column, 6, 103)
    buckets = {'12m2': [], '24m2': [], '40m2': [], '48m2': []}
    for face in all_faces:
        cat = category(face)
        if cat and face.is_disponibles(start, end):
            buckets[cat].append(face)
    return {cat: faces[:requested[cat]] for cat, faces in buckets.items()}, buckets


def persist_demand(client, campaign, start, end, selected, message, note, prices, fees=None):
    faces = [face for group in selected.values() for face in group]
    current = DemandeReservation.objects.filter(client=client, nom_campagne=campaign).first()
    verifier_faces_parc_demande(DemandeReservation(pk=current.pk if current else None), start, end, faces)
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
        'nom_campagne': campaign,
        'date_debut_souhaitee': start,
        'date_fin_souhaitee': end,
        'message': message,
        'notes_staff': note,
        'tarif_mensuel_demande': True,
        'prix_faces_par_format': prices,
        'frais_faces_par_format': fees or {},
    }
    for field, value in values.items():
        setattr(demand, field, value)
    demand.full_clean(exclude=['email', 'telephone'])
    demand.save()
    demand.faces_souhaitees.set(faces)
    demand.supports_souhaites.clear()
    return demand


def quote_prices():
    return {
        'ville:["Ouagadougou","4x3"]': '55000',
        'ville:["Ouagadougou","6x4"]': '200000',
        'ville:["Ouagadougou","7x3"]': '200000',
        'ville:["Ouagadougou","8x3"]': '200000',
        'ville:["Ouagadougou","8x5"]': '600000',
        'ville:["Ouagadougou","10x4"]': '600000',
        'ville:["Ouagadougou","12x4"]': '650000',
    }

with transaction.atomic():
    client = Client.objects.get(nom__iexact=CLIENT_NAME)
    monthly = [
        {
            'name': 'Wave - juin 2026', 'start': date(2026, 6, 1), 'end': date(2026, 6, 30), 'column': 10,
            'requested': {'12m2': 61, '24m2': 6, '40m2': 3, '48m2': 1},
            'message': 'Devis Wave juin 2026, 1 mois : panneaux statiques 12 m? Ouaga, 61 ? 55 000 = 3 355 000 FCFA ; impression dos bleu 61 ? 30 000 = 1 830 000 FCFA. Panneaux 24 m?, 6 ? 200 000 = 1 200 000 FCFA ; impression dos bleu 6 ? 60 000 = 360 000 FCFA. Panneaux g?ants 40 m?, 3 ? 600 000 = 1 800 000 FCFA ; impression b?che + pose 3 ? 380 000 = 1 140 000 FCFA. Panneau g?ant 48 m?, 1 ? 650 000 = 650 000 FCFA ; impression b?che + pose 1 ? 436 000 = 436 000 FCFA. TVA indiqu?e : 18 %.',
            'fees': {
                'ville:["Ouagadougou","parc:4x3"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'dos_bleu', 'quantite': 61, 'prix': '30000'}]},
                'ville:["Ouagadougou","parc:6x4"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'dos_bleu', 'quantite': 6, 'prix': '60000'}]},
                'ville:["Ouagadougou","parc:8x5"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'bache', 'quantite': 3, 'prix': '380000'}]},
                'ville:["Ouagadougou","parc:12x4"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'bache', 'quantite': 1, 'prix': '436000'}]},
            },
        },
        {
            'name': 'Wave - juillet 2026', 'start': date(2026, 7, 1), 'end': date(2026, 7, 31), 'column': 11,
            'requested': {'12m2': 61, '24m2': 6, '40m2': 3, '48m2': 1},
            'message': 'Devis Wave juillet 2026, 1 mois : panneaux statiques 12 m? Ouaga, 61 ? 55 000 = 3 355 000 FCFA ; impression dos bleu 61 ? 30 000 = 1 830 000 FCFA. Panneaux 24 m?, 6 ? 200 000 = 1 200 000 FCFA ; impression dos bleu 6 ? 60 000 = 360 000 FCFA. Panneaux g?ants 40 m?, 3 ? 600 000 = 1 800 000 FCFA ; impression b?che + pose 3 ? 380 000 = 1 140 000 FCFA. Panneau g?ant 48 m?, 1 ? 650 000 = 650 000 FCFA ; tarif d?impression non indiqu?. TVA indiqu?e : 18 %.',
            'fees': {
                'ville:["Ouagadougou","parc:4x3"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'dos_bleu', 'quantite': 61, 'prix': '30000'}]},
                'ville:["Ouagadougou","parc:6x4"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'dos_bleu', 'quantite': 6, 'prix': '60000'}]},
                'ville:["Ouagadougou","parc:8x5"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'bache', 'quantite': 3, 'prix': '380000'}]},
            },
        },
        {
            'name': 'Wave - ao?t 2026', 'start': date(2026, 8, 1), 'end': date(2026, 8, 31), 'column': 12,
            'requested': {'12m2': 60, '24m2': 6, '40m2': 4, '48m2': 1},
            'message': 'Devis Wave ao?t 2026, 1 mois : 60 panneaux statiques 12 m? ? 55 000 FCFA/mois ; 2 faces ? 75 000 FCFA/mois, ECM et DIGICOM ; 6 panneaux 24 m? ? 200 000 FCFA/mois ; 4 g?ants 40 m? ? 600 000 FCFA/mois ; 1 g?ant 48 m? ? 650 000 FCFA/mois. TVA indiqu?e : 18 %.',
            'fees': {},
        },
    ]
    for item in monthly:
        selected, available = select_month(item['start'], item['end'], item['column'], item['requested'])
        counts = {cat: len(selected[cat]) for cat in selected}
        note = (
            f"Faces choisies uniquement dans l?onglet Wave du classeur, disponibles dans la base pour la p?riode. "
            f"Affect?es : 12 m? {counts['12m2']}/{item['requested']['12m2']}, "
            f"24 m? {counts['24m2']}/{item['requested']['24m2']}, "
            f"40 m? {counts['40m2']}/{item['requested']['40m2']}, "
            f"48 m? {counts['48m2']}/{item['requested']['48m2']}. "
            "Les faces sans code ou absentes de la liste ne sont pas ajout?es. Pour ao?t, les deux faces ECM et DIGICOM ? 75 000 FCFA ne sont pas affect?es car elles ne sont pas identifi?es par code dans la liste Wave."
        )
        demand = persist_demand(
            client, item['name'], item['start'], item['end'], selected,
            item['message'], note, quote_prices(), item['fees'],
        )
        print(f'{demand.reference} | {item["name"]} | {sum(counts.values())} faces | {counts}')

    # Mise ? jour de la demande d?j? valid?e septembre-novembre avec les faces stables du classeur.
    existing = DemandeReservation.objects.select_for_update().get(reference='DEM-2026-943CDE')
    reservation = existing.reservation
    if not reservation:
        raise RuntimeError('DEM-2026-943CDE ne poss?de pas de r?servation li?e.')
    sep_oua = rows_for_month(13, 6, 81)
    nov_oua = {f.pk for f in rows_for_month(15, 6, 81)}
    stable_oua = [f for f in sep_oua if f.pk in nov_oua and f.support.ville == 'Ouagadougou' and f.support.format == '4x3']
    sep_bobo = rows_for_month(13, 114, 117)
    nov_bobo = {f.pk for f in rows_for_month(15, 114, 117)}
    bobo = [f for f in sep_bobo if f.pk in nov_bobo and f.support.code == 'BOB-003' and f.label == 'A']
    faces_12m = stable_oua + bobo
    # Add large formats only where the Wave worksheet identifies the exact face across the campaign.
    sep_g = rows_for_month(13, 86, 103)
    nov_g = {f.pk for f in rows_for_month(15, 86, 103)}
    stable_g = [f for f in sep_g if f.pk in nov_g]
    faces_24 = [f for f in stable_g if f.support.format in ('6x4', '7x3', '8x3')]
    faces_40 = [f for f in stable_g if f.support.format in ('8x5', '10x4')]
    faces_48 = [f for f in stable_g if f.support.format == '12x4']
    selected_sep = {'12m2': faces_12m, '24m2': faces_24, '40m2': faces_40, '48m2': faces_48}
    sep_faces = [face for group in selected_sep.values() for face in group]
    if len(faces_12m) != 53 or len(faces_24) != 4 or len(faces_40) != 2 or len(faces_48) != 2:
        raise RuntimeError(f'S?lection sept-nov inattendue : 12m={len(faces_12m)}, 24m={len(faces_24)}, 40m={len(faces_40)}, 48m={len(faces_48)}')
    verifier_faces_parc_demande(
        existing, reservation.date_debut.date(), reservation.date_fin.date(), sep_faces,
        exclude_reservation_ids=(reservation.pk,),
    )
    demand_prices = {
        'ville:["Ouagadougou","4x3"]': '55000',
        'ville:["Bobo-Dioulasso","4x3"]': '55000',
        'ville:["Ouagadougou","6x4"]': '200000',
        'ville:["Ouagadougou","7x3"]': '200000',
        'ville:["Ouagadougou","8x3"]': '200000',
        'ville:["Ouagadougou","8x5"]': '600000',
        'ville:["Ouagadougou","12x4"]': '650000',
    }
    fee_data = {
        'ville:["Ouagadougou","parc:4x3"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'dos_bleu', 'quantite': 58, 'prix': '52500'}]},
        'ville:["Bobo-Dioulasso","parc:4x3"]': {'prix_affichage': '15000'},
        'ville:["Ouagadougou","parc:8x3"]': {'prix_affichage': '0', 'prix_impression': '0', 'impressions': [{'type': 'vinyle', 'quantite': 6, 'prix': '105000'}, {'type': 'bache', 'quantite': 1, 'prix': '168000'}]},
        'ville:["Ouagadougou","parc:8x5"]': {'prix_affichage': '450000', 'prix_impression': '0', 'impressions': [{'type': 'bache', 'quantite': 6, 'prix': '287000'}]},
        'ville:["Ouagadougou","parc:12x4"]': {'prix_affichage': '150000', 'prix_impression': '0', 'impressions': [{'type': 'bache', 'quantite': 2, 'prix': '336000'}]},
    }
    full_message = (
        'Devis Wave ? partir du 1er septembre 2026, dur?e 3 mois (jusqu?au 30 novembre). '
        'Lignes du devis : 54 panneaux 12 m? Ouaga ? 55 000 FCFA/mois ; 2 panneaux 12 m? ? 75 000 FCFA/mois ; '
        '1 panneau 12 m? ? Bobo ? 55 000 FCFA/mois ; 58 impressions vinyle 12 m? ? 52 500 FCFA ; '
        'pose Bobo 2 ? 7 500 FCFA. 6 panneaux 24 m? ? 200 000 FCFA/mois et 6 impressions ? 105 000 FCFA. '
        '4 g?ants 40 m? ? 600 000 FCFA/mois, 2 g?ants 40 m? ? SONABEL ZAD ? 1 000 000 FCFA/mois, '
        '6 impressions b?che ? 287 000 FCFA et 6 poses ? 75 000 FCFA. 2 g?ants 48 m? ? 650 000 FCFA/mois, '
        '2 impressions b?che ? 336 000 FCFA et 2 poses ? 75 000 FCFA. Autres lignes : 1 g?ant 22,3 ? 3 m '
        'au rond-point des Nations Unies, 3 mois ? 1 000 000 FCFA/mois ; impression 468 300 FCFA et pose 100 000 FCFA. '
        'Support m?tallique 8 ? 3 m : 800 000 FCFA ; impression 168 000 FCFA. Impression b?che 16 ? 9 m ? Tampouy : '
        '1 008 000 FCFA et pose 300 000 FCFA. 200 oriflammes pendant 3 mois ? 30 000 FCFA/mois ; 400 impressions vinyle ? 5 000 FCFA. '
        'Montant facture HT indiqu? : 62 753 300 FCFA. Avances HT : 18 825 990 FCFA le 1er octobre 2026, '
        '21 963 655 FCFA le 19 octobre 2026 ; solde HT 21 963 655 FCFA le 23 novembre 2026. '
        'Derni?re version du devis : mention 65 % (une version ant?rieure portait 70 %). TVA indiqu?e sur les lignes : 18 %.'
    )
    notes = (
        'Mise ? jour depuis le classeur Wave et la derni?re version du devis. Faces disponibles affect?es : '
        f'{len(faces_12m)} faces 12 m? (52 Ouaga et BOB-003 A), {len(faces_24)} faces 24 m?, '
        f'{len(faces_40)} faces 40 m? et {len(faces_48)} faces 48 m?. '
        'La liste stable ne fournit pas les 54 faces standard Ouaga + 2 faces premium ECM/DIGICOM demand?es : '
        'seules 52 faces Ouaga 12 m? et la face Bobo BOB-003 A sont affect?es. Les deux faces Bobo de la feuille ne sont pas toutes prises, car le devis n?en demande qu?une. '
        'La liste fournit 4 faces 24 m?, 2 faces 40 m? et 2 faces 48 m? pour toute la p?riode ; les autres emplacements 40 m?, '
        'la face 22,3 ? 3 m, le support m?tallique, le 16 ? 9 m et les 200 oriflammes ne sont pas reli?s ? une face cod?e Wave dans le classeur. '
        'Les lignes chiffr?es non affect?es restent consign?es dans le message du devis; aucune face hors liste n?a ?t? ajout?e.'
    )
    existing.nom_campagne = 'Wave - campagne multi-formats septembre-novembre 2026'
    existing.message = full_message
    existing.notes_staff = notes
    existing.tarif_mensuel_demande = True
    existing.prix_faces_par_format = demand_prices
    existing.frais_faces_par_format = fee_data
    existing.faces_souhaitees.set(sep_faces)
    existing.supports_souhaites.clear()
    existing.save()

    reservation.prix_faces_par_format = {
        'ville:["Ouagadougou","4x3"]': '165000',
        'ville:["Bobo-Dioulasso","4x3"]': '165000',
        'ville:["Ouagadougou","6x4"]': '600000',
        'ville:["Ouagadougou","7x3"]': '600000',
        'ville:["Ouagadougou","8x3"]': '600000',
        'ville:["Ouagadougou","8x5"]': '1800000',
        'ville:["Ouagadougou","12x4"]': '1950000',
    }
    reservation.frais_faces_par_format = fee_data
    reservation.tarif_faces_par_periode = True
    reservation.notes = 'Mise ? jour Wave septembre-novembre 2026. Le devis complet et les ?carts de faces affect?es figurent dans la demande DEM-2026-943CDE.'
    reservation.save()
    wanted_ids = {face.pk for face in sep_faces}
    reservation.lignes.exclude(face_id__in=wanted_ids).delete()
    for face in sep_faces:
        ReservationLigne.objects.get_or_create(reservation=reservation, face=face, defaults={'support': face.support})
    print(f'{existing.reference} | {reservation.reference} | {len(sep_faces)} faces | 12m={len(faces_12m)}, 24m={len(faces_24)}, 40m={len(faces_40)}, 48m={len(faces_48)}')
