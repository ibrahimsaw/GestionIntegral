from calendar import isleap, monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from .exploitation_models import ChargeFixe
from .models import Campagne, EcranBilanMensuel, LigneCampagne
from inventory.models import Support


def fusionner_periodes(periodes):
    fusion = []
    for debut, fin in sorted(periodes):
        if fusion and (debut - fusion[-1][1]).days <= 1:
            fusion[-1] = (fusion[-1][0], max(fin, fusion[-1][1]))
        else:
            fusion.append((debut, fin))
    return fusion


def taxe_sur_periode(taxe_mensuelle, debut, fin):
    total = Decimal('0')
    while debut <= fin:
        jours_mois = monthrange(debut.year, debut.month)[1]
        dernier_jour = min(fin, debut.replace(day=jours_mois))
        total += taxe_mensuelle * ((dernier_jour - debut).days + 1) / jours_mois
        if dernier_jour == fin:
            break
        debut = dernier_jour + timedelta(days=1)
    return total


def periodes_regles_taxe(charges):
    historiques = defaultdict(list)
    for charge in charges:
        if charge.active:
            for format_support in charge.formats.all():
                cle = charge.ville.strip().casefold(), format_support.code, charge.libelle.strip().casefold()
                historiques[cle].append((charge, format_support))
    for historique in historiques.values():
        historique.sort(key=lambda ligne: (ligne[0].date_effet or date.min, ligne[0].pk))
        for index, (charge, format_support) in enumerate(historique):
            suivante = historique[index + 1][0].date_effet if index + 1 < len(historique) else None
            yield charge, format_support, suivante


def taxe_annuelle_sur_periode(taxe_annuelle, debut, fin):
    total = Decimal('0')
    while debut <= fin:
        dernier_jour = min(fin, debut.replace(month=12, day=31))
        total += taxe_annuelle * ((dernier_jour - debut).days + 1) / (366 if isleap(debut.year) else 365)
        if dernier_jour == fin:
            break
        debut = dernier_jour + timedelta(days=1)
    return total


def montant_taxe_face(regles, periodes):
    total = None
    for charge, format_support, suivante in regles:
        for debut, fin in periodes:
            debut = max(debut, charge.date_effet or date.min)
            if suivante:
                if suivante <= debut:
                    continue
                fin = min(fin, suivante - timedelta(days=1))
            if debut > fin:
                continue
            if charge.montant_par_m2 is not None and format_support.superficie and format_support.superficie > 0:
                montant_annuel = charge.montant_par_m2 * Decimal(str(format_support.superficie))
                montant = taxe_annuelle_sur_periode(montant_annuel, debut, fin)
            elif charge.montant_mensuel_par_face is not None:
                montant = taxe_sur_periode(charge.montant_mensuel_par_face, debut, fin)
            else:
                continue
            total = (total or Decimal('0')) + montant
    return total


def arrondir_taxe(montant):
    return None if montant is None else montant.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def regles_taxe_par_format(codes):
    regles = defaultdict(list)
    charges = ChargeFixe.objects.filter(active=True, formats__code__in=codes).distinct().prefetch_related('formats')
    for charge, format_support, suivante in periodes_regles_taxe(charges):
        regles[charge.ville.strip().casefold(), format_support.code].append((charge, format_support, suivante))
    return regles


def taxes_faces_dossier(dossier, campagnes):
    faces = {}
    periodes = defaultdict(list)
    campagnes_actives = [campagne for campagne in campagnes if campagne.statut != Campagne.STATUT_ANNULEE]
    if campagnes_actives:
        lignes = LigneCampagne.objects.filter(campagne__in=campagnes_actives, face__isnull=False).select_related(
            'campagne', 'face__support',
        )
        for ligne in lignes:
            faces[ligne.face_id] = ligne.face
            periodes[ligne.face_id].append((ligne.campagne.date_debut, ligne.campagne.date_fin))
    else:
        demande = dossier.demande
        for face in demande.faces_souhaitees.all():
            faces[face.pk] = face
            periodes[face.pk].append((demande.date_debut_souhaitee, demande.date_fin_souhaitee))

    regles = regles_taxe_par_format({face.support.format for face in faces.values()})

    taxes = {}
    for pk, face in faces.items():
        cle = face.support.ville.strip().casefold(), face.support.format
        taxes[pk] = (face, arrondir_taxe(montant_taxe_face(regles[cle], fusionner_periodes(periodes[pk]))))
    return taxes


def taxes_ecrans_dossier(dossier, campagnes):
    ecrans = {}
    periodes = defaultdict(list)
    actives = [campagne for campagne in campagnes if campagne.statut != Campagne.STATUT_ANNULEE]
    if actives:
        lignes = LigneCampagne.objects.filter(
            campagne__in=actives, support__type_support=Support.TYPE_ECRAN, support__ecran_info__isnull=False,
        ).select_related('campagne', 'support__ecran_info')
        for ligne in lignes:
            debut = max(ligne.campagne.date_debut, ligne.date_debut or ligne.campagne.date_debut)
            fin = min(ligne.campagne.date_fin, ligne.date_fin or ligne.campagne.date_fin)
            if debut <= fin:
                ecrans[ligne.support_id] = ligne.support
                periodes[ligne.support_id].append((debut, fin))
    else:
        demande = dossier.demande
        for support in demande.supports_souhaites.all():
            if support.type_support == Support.TYPE_ECRAN and hasattr(support, 'ecran_info'):
                ecrans[support.pk] = support
                periodes[support.pk].append((demande.date_debut_souhaitee, demande.date_fin_souhaitee))

    return taxes_ecrans_sur_periodes(ecrans, periodes)


def taxes_ecrans_sur_periodes(ecrans, periodes):
    regles = regles_taxe_par_format({support.ecran_info.cellule for support in ecrans.values()})
    bilans = EcranBilanMensuel.objects.filter(ecran__support_id__in=ecrans, taxes_publicitaires_fcfa__isnull=False)
    taxes_mensuelles = {
        (ecran_id, annee, mois): montant for ecran_id, annee, mois, montant in
        bilans.values_list('ecran_id', 'annee', 'mois', 'taxes_publicitaires_fcfa')
    }
    taxes = {}
    for pk, support in ecrans.items():
        ecran = support.ecran_info
        cle = support.ville.strip().casefold(), ecran.cellule
        total = None
        for debut, fin in fusionner_periodes(periodes[pk]):
            while debut <= fin:
                fin_mois = min(fin, debut.replace(day=monthrange(debut.year, debut.month)[1]))
                mensuel = taxes_mensuelles.get((ecran.pk, debut.year, debut.month))
                montant = taxe_sur_periode(mensuel, debut, fin_mois) if mensuel is not None else montant_taxe_face(regles[cle], [(debut, fin_mois)])
                if montant is not None:
                    total = (total or Decimal('0')) + montant
                if fin_mois == fin:
                    break
                debut = fin_mois + timedelta(days=1)
        taxes[pk] = (support, arrondir_taxe(total))
    return taxes
