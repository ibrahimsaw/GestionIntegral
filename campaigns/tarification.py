import json
import re
from calendar import monthrange
from datetime import timedelta
from decimal import Decimal

from django.utils.text import slugify


TYPES_IMPRESSION = {'dos_bleu': 'Dos bleu', 'vinyle': 'Vinyle', 'bache': 'Bâche'}
ORDRE_VILLES = {'ouaga': 0, 'ouagadougou': 0, 'bobo': 1, 'bobodioulasso': 1, 'koudougou': 2}


def ordre_ville_format(ville, libelle, format_support=None):
    from inventory.models import format_sort_key

    cle_ville = slugify(ville or '').replace('-', '')
    categorie = slugify(format_support.categorie).replace('-', '') if format_support else ''
    mesure_absente, surface, code = format_sort_key(format_support or libelle)
    if mesure_absente and (mesure := re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*m[²2]\s*', libelle, re.I)):
        mesure_absente, surface = False, float(mesure[1].replace(',', '.'))
    if categorie == '12m2' or surface == 12:
        rang_format = 0
    elif categorie in ('geant', 'geants') or (not categorie and surface > 12):
        rang_format = 1
    elif 'sucette' in categorie:
        rang_format = 2
    else:
        rang_format = 3
    return ORDRE_VILLES.get(cle_ville, 3 if cle_ville else 4), cle_ville, rang_format, mesure_absente, surface, code


def coefficient_tarif_mensuel(debut, fin):
    jours = (fin - debut).days + 1
    limite = fin + timedelta(days=1)
    mois = (limite.year - debut.year) * 12 + limite.month - debut.month
    anniversaire = limite.replace(day=min(debut.day, monthrange(limite.year, limite.month)[1]))
    return Decimal(min((jours + 29) // 30, mois + (anniversaire < limite)))


def lignes_impression(frais, ville, code):
    ligne = tarif_par_ville(frais, ville, code, {})
    return [
        {**article, 'label': TYPES_IMPRESSION[article['type']],
         'total': Decimal(article['prix']) * article['quantite']}
        for article in ligne.get('impressions', [])
    ]


def cle_tarif_ville(ville, code):
    ville = (ville or '').strip()
    return 'ville:' + json.dumps([ville, code], ensure_ascii=False, separators=(',', ':')) if ville else code


def tarif_par_ville(tarifs, ville, code, defaut=None):
    return tarifs.get(cle_tarif_ville(ville, code), tarifs.get(code, defaut))
