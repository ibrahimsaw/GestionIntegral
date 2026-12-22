"""Montants des prestations de branding, arrondis au franc par ligne."""
from decimal import Decimal, ROUND_HALF_UP


ZERO = Decimal('0')
UN_FRANC = Decimal('1')


def _dec(valeur):
    if valeur is None or valeur == '':
        return ZERO
    return valeur if isinstance(valeur, Decimal) else Decimal(str(valeur))


def texte_nombre(valeur):
    """20.00 -> « 20 », 2.50 -> « 2,5 » (virgule décimale, sans zéros inutiles)."""
    return format(_dec(valeur).normalize(), 'f').replace('.', ',')


def arrondi(valeur):
    """Arrondit au franc, demi supérieur."""
    return _dec(valeur).quantize(UN_FRANC, rounding=ROUND_HALF_UP)


def total_ligne(prix_unitaire, quantite):
    return arrondi(_dec(prix_unitaire) * _dec(quantite))


def totaux(totaux_lignes):
    # Les anciennes colonnes sont conservées pour les bases déjà déployées.
    total = sum((_dec(t) for t in totaux_lignes), ZERO)
    return {'ht': total, 'tva': ZERO, 'ttc': total}


# ── Montant en lettres (français) ────────────────────────────────────────────
_UNITES = [
    'zéro', 'un', 'deux', 'trois', 'quatre', 'cinq', 'six', 'sept', 'huit', 'neuf', 'dix',
    'onze', 'douze', 'treize', 'quatorze', 'quinze', 'seize', 'dix-sept', 'dix-huit', 'dix-neuf',
]
_DIZAINES = {2: 'vingt', 3: 'trente', 4: 'quarante', 5: 'cinquante', 6: 'soixante'}


def _moins_de_cent(n):
    if n < 20:
        return _UNITES[n]
    if n < 70:
        dizaine, unite = divmod(n, 10)
        base = _DIZAINES[dizaine]
        if unite == 0:
            return base
        return f'{base} et un' if unite == 1 else f'{base}-{_UNITES[unite]}'
    if n < 80:  # 70-79 : soixante-dix…
        reste = n - 60
        return 'soixante et onze' if reste == 11 else f'soixante-{_UNITES[reste]}'
    # 80-99 : quatre-vingt(s)
    reste = n - 80
    return 'quatre-vingts' if reste == 0 else f'quatre-vingt-{_UNITES[reste]}'


def _moins_de_mille(n, final):
    """`final` : le groupe termine le nombre (accord de « cent » et « vingts »)."""
    centaines, reste = divmod(n, 100)
    morceaux = []
    if centaines:
        if centaines == 1:
            morceaux.append('cent')
        else:
            morceaux.append(f'{_UNITES[centaines]} cent' + ('s' if reste == 0 and final else ''))
    if reste:
        texte = _moins_de_cent(reste)
        if not final and texte.endswith('quatre-vingts'):
            texte = texte[:-1]
        morceaux.append(texte)
    return ' '.join(morceaux)


def montant_en_lettres(montant, devise='Francs CFA'):
    n = int(arrondi(montant))
    if n < 0:
        raise ValueError('Montant négatif')
    if n == 0:
        return f'zéro {devise}'
    milliards, reste = divmod(n, 1_000_000_000)
    millions, reste = divmod(reste, 1_000_000)
    milliers, reste = divmod(reste, 1000)
    parties = []
    if milliards:
        parties.append(f"{_moins_de_mille(milliards, True)} milliard{'s' if milliards > 1 else ''}")
    if millions:
        parties.append(f"{_moins_de_mille(millions, True)} million{'s' if millions > 1 else ''}")
    if milliers:
        parties.append('mille' if milliers == 1 else f'{_moins_de_mille(milliers, False)} mille')
    if reste:
        parties.append(_moins_de_mille(reste, True))
    # « un million de francs », mais « un million deux cents francs »
    liaison = ' de' if (milliards or millions) and not (milliers or reste) else ''
    return ' '.join(parties) + f'{liaison} {devise}'
