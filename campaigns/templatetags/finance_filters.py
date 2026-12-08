from decimal import ROUND_HALF_UP, Decimal

from django import template
from django.utils.html import format_html

register = template.Library()
ESPACE = ' '


def _decimal(valeur):
    return Decimal(str(valeur))


@register.filter
def millions(valeur):
    """48 500 000 -> « 48,5 M » ; sous 10 000 FCFA, le montant exact est conservé."""
    if valeur in (None, ''):
        return '—'
    montant = _decimal(valeur)
    if montant != 0 and abs(montant) < 10000:
        return f'{montant.quantize(Decimal("1"), ROUND_HALF_UP):,.0f}'.replace(',', ESPACE) + ' FCFA'
    en_millions = montant / Decimal(1_000_000)
    chiffres = Decimal('0.1') if abs(en_millions) >= 1 else Decimal('0.01')
    texte = f'{en_millions.quantize(chiffres, ROUND_HALF_UP):f}'.replace('.', ',')
    for fin_inutile in (',00', ',0'):
        if texte.endswith(fin_inutile):
            texte = texte[:-len(fin_inutile)]
    return f'{texte} M' if texte not in ('-0', '') else '0 M'


@register.filter
def fcfa(valeur):
    """Montant exact, utilisé en info-bulle."""
    if valeur in (None, ''):
        return '—'
    return _format_fcfa(valeur) + ' FCFA'


@register.filter
def fcfa_small(valeur):
    if valeur in (None, ''):
        return '—'
    return format_html('{} <small class="finance-currency">FCFA</small>', _format_fcfa(valeur))


def _format_fcfa(valeur):
    return f'{_decimal(valeur).quantize(Decimal("1"), ROUND_HALF_UP):,.0f}'.replace(',', ESPACE)


@register.filter
def pourcentage(valeur):
    if valeur is None:
        return '—'
    return f'{_decimal(valeur):.1f}'.replace('.', ',') + ' %'
