from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django import forms
from django.db.models import Case, Exists, F, OuterRef, Q, Sum, When
from django.utils import timezone

from inventory.models import FacePanneau, FormatSupport, Maintenance, Support

from .charges_faces import montant_taxe_face, regles_taxe_par_format, taxe_sur_periode, taxes_ecrans_sur_periodes
from .exploitation_models import Amortissement, ChargeExploitation, Exploitation, FactureClient
from .models import Campagne, Client, EcranBilanMensuel, LigneCampagne


class FiltresFinanceForm(forms.Form):
    periode = forms.ChoiceField(choices=[('mois', 'Mois en cours'), ('trimestre', 'Trimestre en cours'), ('annee', 'Année en cours'), ('personnalisee', 'Personnalisée')], required=False)
    debut = forms.DateField(required=False, label='Du', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    fin = forms.DateField(required=False, label='Au', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    ville = forms.ChoiceField(required=False)
    format = forms.ModelChoiceField(FormatSupport.objects.all(), required=False, empty_label='Tous les formats')
    support = forms.ModelChoiceField(Support.objects.order_by('code'), required=False, empty_label='Tous les supports')
    client = forms.ModelChoiceField(Client.objects.order_by('nom'), required=False, empty_label='Tous les clients et agences', label='Client / agence')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        villes = Support.objects.exclude(ville='').order_by('ville').values_list('ville', flat=True).distinct()
        self.fields['ville'].choices = [('', 'Toutes les villes'), *((ville, ville) for ville in villes)]
        for nom, champ in self.fields.items():
            champ.widget.attrs['class'] = 'form-control' if nom in ('debut', 'fin') else 'form-select'

    def clean(self):
        data = super().clean()
        if data.get('periode') == 'personnalisee':
            debut, fin = data.get('debut'), data.get('fin')
            if not debut or not fin or debut > fin:
                raise forms.ValidationError('Indiquez les deux dates dans l’ordre chronologique.')
        return data


def periode_finance(filtres, aujourdhui):
    periode = filtres.get('periode')
    annee, mois = aujourdhui.year, aujourdhui.month
    if periode == 'personnalisee':
        return filtres['debut'], filtres['fin']
    if periode == 'annee':
        return date(annee, 1, 1), date(annee, 12, 31)
    debut = mois if periode != 'trimestre' else ((mois - 1) // 3) * 3 + 1
    fin = debut + 2 if periode == 'trimestre' else mois
    return date(annee, debut, 1), date(annee, fin, monthrange(annee, fin)[1])


def campagnes_finance(filtres):
    campagnes = Campagne.objects.filter(est_mere=False).exclude(statut=Campagne.STATUT_ANNULEE).select_related('client', 'agence')
    client = filtres.get('client')
    if client:
        campagnes = campagnes.filter(agence=client) if client.type_entite == Client.TYPE_AGENCE else campagnes.filter(client=client)
    supports = supports_finance(filtres)
    if any(filtres.get(nom) for nom in ('ville', 'format', 'support')):
        lignes = LigneCampagne.objects.filter(campagne_id=OuterRef('pk')).filter(
            Q(support__in=supports) | Q(face__support__in=supports) | Q(emplacement__support_installe__in=supports),
        )
        campagnes = campagnes.filter(Exists(lignes))
    return campagnes, supports


def supports_finance(filtres):
    supports = Support.objects.all()
    if filtres.get('ville'):
        supports = supports.filter(ville=filtres['ville'])
    if filtres.get('support'):
        supports = supports.filter(pk=filtres['support'].pk)
    if filtres.get('format'):
        supports = supports.annotate(format_finance=Case(
            When(type_support=Support.TYPE_ECRAN, then=F('ecran_info__cellule')), default=F('format'),
        )).filter(format_finance=filtres['format'].code)
    return supports


def activite_finance(campagnes, debut, fin, aujourdhui):
    """Valorise la diffusion au prorata des dates des campagnes.

    Retourne les totaux, les clients classés par CA cumulé (liste complète), l'évolution
    mensuelle et la valeur de chaque campagne sur la période (utile à l'analyse par support).
    """
    annee = fin.year
    debut_annee, fin_annee = date(annee, 1, 1), date(annee, 12, 31)
    reference = min(fin, aujourdhui)
    totaux = {'periode': Decimal('0'), 'cumule': Decimal('0'), 'securise': Decimal('0')}
    clients = defaultdict(lambda: Decimal('0'))
    evolution = {mois: Decimal('0') for mois in range(1, 13)}
    par_campagne = {}
    pertinentes = campagnes.filter(
        date_debut__lte=max(fin, fin_annee), date_fin__gte=min(debut, debut_annee),
    ).exclude(statut=Campagne.STATUT_BROUILLON)
    for campagne in pertinentes:
        jours_campagne = (campagne.date_fin - campagne.date_debut).days + 1
        if jours_campagne <= 0:
            continue
        prix_jour = (campagne.montant_total() + campagne.montant_total_affichage() + campagne.montant_total_impression()) / jours_campagne

        def valoriser(premier, dernier):
            jours = (min(campagne.date_fin, dernier) - max(campagne.date_debut, premier)).days + 1
            return prix_jour * max(0, jours)

        valeur_periode = valoriser(debut, reference)
        totaux['periode'] += valeur_periode
        par_campagne[campagne.pk] = valeur_periode
        cumule = valoriser(debut_annee, reference)
        totaux['cumule'] += cumule
        totaux['securise'] += valoriser(debut_annee, fin_annee)
        if cumule:
            clients[campagne.client] += cumule
        for mois in evolution:
            evolution[mois] += valoriser(date(annee, mois, 1), min(reference, date(annee, mois, monthrange(annee, mois)[1])))
    classement = sorted(clients.items(), key=lambda ligne: ligne[1], reverse=True)
    maximum = max(evolution.values()) or Decimal('1')
    courbe = [(date(annee, mois, 1), montant, int(montant * 100 / maximum)) for mois, montant in evolution.items()]
    return totaux, classement, courbe, par_campagne


def classement_clients(classement, limite=5):
    """Les `limite` premiers clients, puis « Autres clients » et le total cumulé."""
    total = sum((montant for _, montant in classement), Decimal('0'))
    principaux = classement[:limite]
    autres = total - sum((montant for _, montant in principaux), Decimal('0'))
    maximum = max([montant for _, montant in principaux] + [autres, Decimal('1')])
    return {
        'principaux': [(client, montant, int(montant * 100 / maximum)) for client, montant in principaux],
        'autres': autres if len(classement) > limite else None,
        'autres_part': int(autres * 100 / maximum) if len(classement) > limite else 0,
        'total': total,
    }


def facturation_clients(campagnes, debut, fin, reference, cumule_realise):
    """Facturation, encaissements et créances des clients, à la date de référence."""
    debut_annee = date(fin.year, 1, 1)
    factures = list(
        FactureClient.objects.filter(campagne__in=campagnes, date__lte=reference)
        .select_related('campagne__exploitation').prefetch_related('encaissements')
    )
    zero = Decimal('0')
    facture_cumule = sum((f.montant for f in factures if f.date >= debut_annee), zero)
    echues = non_echues = zero
    nombre_echues = sans_bti = 0
    encaisse_periode = zero
    for facture in factures:
        encaissements = [e for e in facture.encaissements.all() if e.date <= reference]
        encaisse_periode += sum((e.montant for e in encaissements if debut <= e.date <= fin), zero)
        solde = facture.montant - sum((e.montant for e in encaissements), zero)
        if solde > 0:
            if facture.echeance and facture.echeance < reference:
                echues += solde
                nombre_echues += 1
            else:
                non_echues += solde
        exploitation = facture.campagne.exploitation
        if exploitation and exploitation.statut_bc_client == Exploitation.BonClient.ATTENDU:
            sans_bti += 1
    return {
        'facture': sum((f.montant for f in factures if debut <= f.date <= fin), zero),
        'encaisse': encaisse_periode,
        'a_facturer': max(zero, cumule_realise - facture_cumule),
        'a_encaisser': echues + non_echues,
        'non_echues': non_echues, 'echues': echues,
        'nombre_echues': nombre_echues, 'sans_bti': sans_bti,
        'nombre': len(factures),
    }


def montant_amortissement(amortissement, debut, fin):
    total = Decimal('0')
    premier, dernier = max(debut, amortissement.date_debut), min(fin, amortissement.date_fin or fin)
    while premier <= dernier:
        jours_mois = monthrange(premier.year, premier.month)[1]
        fin_mois = min(dernier, premier.replace(day=jours_mois))
        total += amortissement.montant_mensuel * ((fin_mois - premier).days + 1) / jours_mois
        premier = fin_mois + timedelta(days=1)
    return total


def charges_manuelles(supports, campagnes, filtres, debut, fin):
    """Amortissements, locations de confrères et autres charges saisies à la main."""
    ciblage = any(filtres.get(nom) for nom in ('ville', 'format', 'support'))
    client = filtres.get('client')
    amortissements = Amortissement.objects.filter(actif=True, date_debut__lte=fin).filter(Q(date_fin__isnull=True) | Q(date_fin__gte=debut))
    charges = ChargeExploitation.objects.filter(date__range=(debut, fin))
    if client:
        amortissements = amortissements.none()
        charges = charges.filter(campagne__in=campagnes)
    elif ciblage:
        amortissements = amortissements.filter(support__in=supports)
        charges = charges.filter(Q(support__in=supports) | Q(campagne__in=campagnes))
    par_support = defaultdict(lambda: Decimal('0'))
    total_amortissement = Decimal('0')
    for amortissement in amortissements:
        montant = montant_amortissement(amortissement, debut, fin)
        total_amortissement += montant
        if amortissement.support_id:
            par_support[amortissement.support_id] += montant
    totaux = charges.aggregate(
        location=Sum('montant', filter=Q(categorie=ChargeExploitation.Categorie.LOCATION_CONFRERES), default=0),
        autres=Sum('montant', filter=Q(categorie=ChargeExploitation.Categorie.AUTRE), default=0),
    )
    return {
        'amortissements': total_amortissement, 'location_confreres': totaux['location'], 'autres': totaux['autres'],
        'par_support': par_support,
    }


def proratiser(montant_mensuel, debut, fin):
    return None if montant_mensuel is None else taxe_sur_periode(montant_mensuel, debut, fin)


def ajouter(total, montant):
    return total if montant is None else (total or 0) + montant


def charges_inventaire(supports, debut, fin):
    supports = supports.filter(actif=True)
    faces = FacePanneau.objects.filter(support__in=supports).select_related('support')
    regles = regles_taxe_par_format({face.support.format for face in faces})
    par_support = defaultdict(lambda: Decimal('0'))
    taxes = []
    for face in faces:
        montant = montant_taxe_face(regles[face.support.ville.strip().casefold(), face.support.format], [(debut, fin)])
        taxes.append(montant)
        par_support[face.support_id] += montant or 0
    ecrans = {support.pk: support for support in supports.filter(ecran_info__isnull=False).select_related('ecran_info')}
    for pk, (_, montant) in taxes_ecrans_sur_periodes(ecrans, dict.fromkeys(ecrans, [(debut, fin)])).items():
        taxes.append(montant)
        par_support[pk] += montant or 0

    depenses = Maintenance.objects.filter(support__in=supports, date_intervention__date__range=(debut, fin))
    totaux_interventions = depenses.aggregate(deplacement=Sum('cout_deplacement_fcfa'), reparation=Sum('cout_reparation_fcfa'))
    for support_id, deplacement, reparation in depenses.values_list('support_id', 'cout_deplacement_fcfa', 'cout_reparation_fcfa'):
        par_support[support_id] += (deplacement or 0) + (reparation or 0)
    electricite = maintenance_led = autres_led = None
    for bilan in EcranBilanMensuel.objects.filter(ecran__support_id__in=ecrans, annee__range=(debut.year, fin.year)).select_related('ecran'):
        debut_mois = date(bilan.annee, bilan.mois, 1)
        fin_mois = debut_mois.replace(day=monthrange(bilan.annee, bilan.mois)[1])
        if not (debut_mois <= fin and fin_mois >= debut):
            continue
        premier, dernier = max(debut, debut_mois), min(fin, fin_mois)
        autres = [bilan.loyer_site_fcfa, bilan.frais_techniques_fcfa, bilan.autres_charges_fcfa]
        valeurs = {
            'electricite': proratiser(bilan.cout_electricite_fcfa, premier, dernier),
            'maintenance': proratiser(bilan.maintenance_fcfa, premier, dernier),
            'autres': None if all(m is None for m in autres) else proratiser(sum(m or 0 for m in autres), premier, dernier),
        }
        electricite = ajouter(electricite, valeurs['electricite'])
        maintenance_led = ajouter(maintenance_led, valeurs['maintenance'])
        autres_led = ajouter(autres_led, valeurs['autres'])
        par_support[bilan.ecran.support_id] += sum((v or 0 for v in valeurs.values()), Decimal('0'))
    interventions = sum(montant or 0 for montant in totaux_interventions.values()) if any(montant is not None for montant in totaux_interventions.values()) else None
    led = [montant for montant in (electricite, maintenance_led, autres_led) if montant is not None]
    return {
        'taxes': sum(montant or 0 for montant in taxes) if any(montant is not None for montant in taxes) else None,
        'taxes_manquantes': taxes.count(None),
        'led': sum(led) if led else None,
        'electricite': electricite, 'maintenance_led': maintenance_led, 'autres_led': autres_led,
        'interventions': interventions,
        'par_support': par_support,
    }


def prestations_par_mois(bons, annee, reference):
    """Montants d'impression et de pose réalisés, mois par mois (index 1 à 12)."""
    mois = {numero: {'impression': Decimal('0'), 'pose': Decimal('0')} for numero in range(1, 13)}
    for bon in bons.filter(termine_le__range=(date(annee, 1, 1), min(reference, date(annee, 12, 31)))).defer('pdf').prefetch_related('lignes'):
        mois[bon.termine_le.month][bon.nature] += bon.montant_realise
    return mois


def composer_charges(inventaire, prestations, manuelles):
    """Les huit rubriques de la maquette, le total et les résultats avant et après amortissements."""
    inventaire = inventaire or {}
    rubriques = [
        ('Taxes municipales', inventaire.get('taxes')),
        ('Amortissements', manuelles['amortissements']),
        ('Impression', prestations['impression']),
        ('Pose et dépose', prestations['pose']),
        ('Location confrères', manuelles['location_confreres']),
        ('Électricité LED', inventaire.get('electricite')),
        ('Maintenance et entretien', (inventaire.get('interventions') or 0) + (inventaire.get('maintenance_led') or 0)
         if inventaire.get('interventions') is not None or inventaire.get('maintenance_led') is not None else None),
        ('Autres charges', (manuelles['autres'] or 0) + (inventaire.get('autres_led') or 0)),
    ]
    total = sum((Decimal(montant or 0) for _, montant in rubriques), Decimal('0'))
    maximum = max([Decimal(montant or 0) for _, montant in rubriques] + [Decimal('1')])
    return {
        'rubriques': [(libelle, montant, int(Decimal(montant or 0) * 100 / maximum)) for libelle, montant in rubriques],
        'total': total, 'amortissements': Decimal(manuelles['amortissements']),
    }


def rentabilite(ca, charges):
    avant = ca - (charges['total'] - charges['amortissements'])
    apres = ca - charges['total']
    return {
        'avant': avant, 'apres': apres,
        'marge_avant': (avant * 100 / ca).quantize(Decimal('0.1')) if ca else None,
        'marge_apres': (apres * 100 / ca).quantize(Decimal('0.1')) if ca else None,
    }


def evolution_mensuelle(evolution_ca, calculer_charges, reference):
    """CA, charges et résultat de chaque mois de l'année, jusqu'à la date de référence."""
    lignes = []
    for mois, ca, _ in evolution_ca:
        debut, fin = mois, mois.replace(day=monthrange(mois.year, mois.month)[1])
        charges = calculer_charges(mois.month, debut, min(fin, reference)) if debut <= reference else Decimal('0')
        lignes.append({'mois': mois, 'ca': ca, 'charges': charges, 'resultat': ca - charges})
    maximum = max([max(ligne['ca'], ligne['charges'], ligne['resultat']) for ligne in lignes] + [Decimal('1')])
    for ligne in lignes:
        for cle in ('ca', 'charges', 'resultat'):
            ligne[f'{cle}_part'] = int(max(ligne[cle], Decimal('0')) * 100 / maximum)
    return lignes


def supports_rentabilite_negative(campagnes, par_campagne, charges_par_support, supports):
    """Supports dont les charges de la période dépassent le CA qui leur est attribué.

    Le CA d'une campagne est réparti à parts égales entre les supports de ses lignes.
    """
    chiffre = defaultdict(lambda: Decimal('0'))
    supports_campagne = defaultdict(set)
    for campagne_id, support_id, face_support_id, emplacement_support_id in LigneCampagne.objects.filter(
        campagne__in=list(par_campagne),
    ).values_list('campagne_id', 'support_id', 'face__support_id', 'emplacement__support_installe'):
        identifiant = support_id or face_support_id or emplacement_support_id
        if identifiant:
            supports_campagne[campagne_id].add(identifiant)
    for campagne_id, valeur in par_campagne.items():
        if supports_campagne[campagne_id]:
            part = valeur / len(supports_campagne[campagne_id])
            for support_id in supports_campagne[campagne_id]:
                chiffre[support_id] += part
    ids = set(supports.filter(actif=True).values_list('pk', flat=True))
    return sorted(pk for pk, charge in charges_par_support.items() if pk in ids and charge > chiffre[pk])
