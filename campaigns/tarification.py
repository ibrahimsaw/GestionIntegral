import json
from calendar import monthrange
from datetime import timedelta
from decimal import Decimal


TYPES_IMPRESSION = {'dos_bleu': 'Dos bleu', 'vinyle': 'Vinyle', 'bache': 'Bâche'}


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
