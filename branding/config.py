"""Réglages du module Branding : émetteur des devis et règles de calcul."""

from django.conf import settings

# Préfixe des références de devis : <PREFIXE>/<AAMM>-<NNNN> (ex. BRD/2612-0001).
# Volontairement différent de « JA/YM/… » pour ne pas entrer en collision avec la
# numérotation des devis déjà émis par l'ERP de l'entreprise.
REFERENCE_PREFIX = getattr(settings, 'BRANDING_REFERENCE_PREFIX', 'BRD')

VALIDITE_JOURS = 15  # constaté sur les trois devis types : proposition + 15 jours
DEVISE = 'XOF'
DEVISE_LETTRES = 'Francs CFA'

# Coordonnées de l'émetteur, reprises des devis INTEGRAL SARL.
EMETTEUR = {
    'nom': 'INTEGRAL SARL',
    'adresse': [
        'Ouaga 2000 - Rue El hadj Malick ZOROME - Lot : 34,',
        'Parcelle : 07 , Section I',
        '01 BP 5555 Ouagadougou 01',
    ],
    'telephones': '+226 25 37 40 48 - +226 25 37 60 38',
    'email': 'info@promopub-integral.com',
    'site': 'www.promopub-integral.com',
    'pied_page': [
        "RCCM BF OUA 2000 B 685 · IFU 00001260 K · Régime d’imposition réel normal · Division fiscale D.M.E",
        'SGBB 10093200401-24 · BOA 01112130002-71 · UBA 402140000027-96 · IB BANK 04922300121-76',
    ],
}
