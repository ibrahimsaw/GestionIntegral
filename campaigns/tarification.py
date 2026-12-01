import json
from decimal import Decimal


TYPES_IMPRESSION = {'dos_bleu': 'Dos bleu', 'vinyle': 'Vinyle', 'bache': 'Bâche'}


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
