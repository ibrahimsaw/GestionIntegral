import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "geoad.settings")
import django
django.setup()

"""Import des demandes Publicom et SOCOGHAF, contr?le des faces sur le classeur 2026."""

from datetime import date
from django.db import transaction
from campaigns.models import Client, DemandeReservation
from campaigns.views import verifier_faces_parc_demande
from inventory.models import FacePanneau

PUBLICOM_FACES = [
    ('OUA-009', 'A'), ('OUA-014', 'A'), ('OUA-035', 'A'),
    ('OUA-058', 'A'), ('OUA-064', 'A'), ('OUA-091', 'A'),
    ('OUA-102', 'A'), ('OUA-105', 'A'), ('OUA-117', 'A'),
    ('OUA-123', 'A'), ('OUA-126', 'A'), ('OUA-138', 'A'),
    ('OUA-148', 'A'), ('OUA-150', 'A'),
]
SOCOGHAF_BOBO_FACES = [
    ('BOB-004', 'A'), ('BOB-007', 'A'), ('BOB-009', 'A'),
    ('BOB-010', 'B'), ('BOB-012', 'A'), ('BOB-012', 'B'),
    ('BOB-013', 'B'), ('BOB-015', 'A'), ('BOB-018', 'B'),
    ('BOB-021', 'B'), ('BOB-022', 'B'), ('BOB-023', 'A'),
    ('BOB-025', 'A'), ('BOB-030', 'A'), ('BOB-031', 'A'),
]

def load_faces(codes):
    faces = [FacePanneau.objects.select_related('support').get(support__code=code, label=label) for code, label in codes]
    if len(faces) != len(set(face.pk for face in faces)):
        raise RuntimeError('Une face est r?p?t?e dans la s?lection.')
    return faces

def save_demand(client_name, campaign, start, end, faces, message, notes, prices, fees=None):
    client = Client.objects.get(nom__iexact=client_name)
    current = DemandeReservation.objects.filter(client=client, nom_campagne=campaign).first()
    verifier_faces_parc_demande(DemandeReservation(pk=current.pk if current else None), start, end, faces)
    demand = current or DemandeReservation()
    values = {
        'client': client, 'type_client': DemandeReservation.TYPE_CLIENT_EXISTANT,
        'reference_client_saisie': client.reference, 'statut': DemandeReservation.STATUT_EN_COURS,
        'nom_contact': client.nom, 'societe': client.nom, 'email': client.email or '',
        'telephone': client.telephone or '', 'accepte_contact': False,
        'nom_campagne': campaign, 'date_debut_souhaitee': start, 'date_fin_souhaitee': end,
        'message': message, 'notes_staff': notes, 'tarif_mensuel_demande': True,
        'prix_faces_par_format': prices, 'frais_faces_par_format': fees or {},
    }
    for field, value in values.items():
        setattr(demand, field, value)
    demand.full_clean(exclude=['email', 'telephone'])
    demand.save()
    demand.faces_souhaitees.set(faces)
    return demand

with transaction.atomic():
    publicom_faces = load_faces(PUBLICOM_FACES)
    if len(publicom_faces) != 14:
        raise RuntimeError('Publicom doit conserver uniquement les 14 faces list?es et disponibles.')
    publicom = save_demand(
        'PUBLICOM', 'Publicom - panneaux statiques Ouagadougou 12 m? (25 f?vrier 2026 - 24 janvier 2027)',
        date(2026, 2, 25), date(2027, 1, 24), publicom_faces,
        'Demande initiale : 16 faces statiques 12 m? ? Ouagadougou, 60 000 FCFA par face et par mois, du 25 f?vrier 2026 au 24 janvier 2027 (960 000 FCFA/mois demand?). 14 faces list?es et disponibles ont pu ?tre associ?es ; 2 faces demand?es restent ? identifier.',
        'Contr?le du classeur Faces_par_client_et_par_type_2026.xlsx et disponibilit? dans la base sur toute la p?riode. 14 faces list?es retenues : OUA-009 A, OUA-014 A, OUA-035 A, OUA-058 A, OUA-064 A, OUA-091 A, OUA-102 A, OUA-105 A, OUA-117 A, OUA-123 A, OUA-126 A, OUA-138 A, OUA-148 A et OUA-150 A. Les 2 faces manquantes ne sont pas ajout?es hors liste. Montant enregistr? pour 14 faces : 840 000 FCFA/mois, 10 080 000 FCFA pour 12 mois.',
        {'ville:["Ouagadougou","4x3"]': '60000'},
    )
    soco_faces = load_faces(SOCOGHAF_BOBO_FACES)
    if len(soco_faces) != 15:
        raise RuntimeError('SOCOGHAF Bobo doit conserver les 15 faces list?es.')
    soco = save_demand(
        'SOCOGHAF', 'SOCOGHAF - panneaux statiques Bobo-Dioulasso (mars-d?cembre 2026)',
        date(2026, 3, 1), date(2026, 12, 31), soco_faces,
        'Partie Bobo-Dioulasso du devis SOCOGHAF : 15 faces statiques 12 m?, 52 500 FCFA par face et par mois, du 1er mars au 31 d?cembre 2026. Location : 787 500 FCFA/mois, soit 7 875 000 FCFA. Pose affiches : 7 500 FCFA par face, soit 112 500 FCFA. TVA indiqu?e au devis : 18 %. Modalit?s : 50 % ? la commande et 50 % en milieu de campagne.',
        'Les 15 faces Bobo retenues figurent dans l?onglet SOCOGHAF du classeur et sont disponibles dans la base sur toute la p?riode : BOB-004 A, BOB-007 A, BOB-009 A, BOB-010 B, BOB-012 A, BOB-012 B, BOB-013 B, BOB-015 A, BOB-018 B, BOB-021 B, BOB-022 B, BOB-023 A, BOB-025 A, BOB-030 A et BOB-031 A. La partie Ouagadougou de 14 faces est d?j? dans la demande valid?e DEM-2026-E8F202 ; elle n?est pas recr??e ici.',
        {'ville:["Bobo-Dioulasso","4x3"]': '52500'},
        {'ville:["Bobo-Dioulasso","4x3"]': {'prix_affichage': '7500'}},
    )
    print(f'{publicom.reference} | Publicom | {len(publicom_faces)} faces | 2026-02-25 - 2027-01-24')
    print(f'{soco.reference} | SOCOGHAF Bobo | {len(soco_faces)} faces | 2026-03-01 - 2026-12-31')

