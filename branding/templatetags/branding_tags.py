from django import template

from branding.calculs import arrondi, texte_nombre

register = template.Library()
NBSP = '\u00a0'

BADGES = {
    'brouillon': 'bs-brouillon', 'accepte': 'bs-en_cours',
    'refuse': 'bs-annulee', 'realise': 'bs-terminee',
}


@register.filter
def montant(valeur):
    """5045433 -> « 5 045 433 » (espaces insécables)."""
    if valeur in (None, ''):
        return ''
    return f'{int(arrondi(valeur)):,}'.replace(',', NBSP)


@register.filter
def nombre(valeur):
    """Quantité ou dimension sans zéros inutiles : 20.00 -> 20, 2.50 -> 2,5."""
    if valeur in (None, ''):
        return ''
    return texte_nombre(valeur)


@register.filter
def badge_statut(statut):
    return BADGES.get(statut, 'bs-brouillon')
