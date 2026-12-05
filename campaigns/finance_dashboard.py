from calendar import monthrange
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django import forms
from django.db.models import Case, Exists, F, OuterRef, Q, Sum, When
from django.utils import timezone

from inventory.models import FacePanneau, FormatSupport, Maintenance, Support

from .charges_faces import montant_taxe_face, regles_taxe_par_format, taxe_sur_periode, taxes_ecrans_sur_periodes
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
    annee = fin.year
    debut_annee, fin_annee = date(annee, 1, 1), date(annee, 12, 31)
    reference = min(fin, aujourdhui)
    totaux = {'periode': Decimal('0'), 'cumule': Decimal('0'), 'securise': Decimal('0')}
    clients = defaultdict(lambda: Decimal('0'))
    evolution = {mois: Decimal('0') for mois in range(1, 13)}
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

        totaux['periode'] += valoriser(debut, reference)
        cumule = valoriser(debut_annee, reference)
        totaux['cumule'] += cumule
        totaux['securise'] += valoriser(debut_annee, fin_annee)
        if cumule:
            clients[campagne.client] += cumule
        for mois in evolution:
            evolution[mois] += valoriser(date(annee, mois, 1), min(reference, date(annee, mois, monthrange(annee, mois)[1])))
    maximum = max(evolution.values()) or Decimal('1')
    return totaux, sorted(clients.items(), key=lambda ligne: ligne[1], reverse=True)[:10], [
        (date(annee, mois, 1), montant, int(montant * 100 / maximum)) for mois, montant in evolution.items()
    ]


def charges_inventaire(supports, debut, fin):
    supports = supports.filter(actif=True)
    faces = FacePanneau.objects.filter(support__in=supports).select_related('support')
    regles = regles_taxe_par_format({face.support.format for face in faces})
    taxes = [montant_taxe_face(regles[face.support.ville.strip().casefold(), face.support.format], [(debut, fin)]) for face in faces]
    ecrans = {support.pk: support for support in supports.filter(ecran_info__isnull=False).select_related('ecran_info')}
    taxes.extend(montant for _, montant in taxes_ecrans_sur_periodes(ecrans, dict.fromkeys(ecrans, [(debut, fin)])).values())

    depenses = Maintenance.objects.filter(support__in=supports, date_intervention__date__range=(debut, fin)).aggregate(
        deplacement=Sum('cout_deplacement_fcfa'), reparation=Sum('cout_reparation_fcfa'),
    )
    cout_led = None
    for bilan in EcranBilanMensuel.objects.filter(ecran__support_id__in=ecrans, annee__range=(debut.year, fin.year)):
        debut_mois = date(bilan.annee, bilan.mois, 1)
        fin_mois = debut_mois.replace(day=monthrange(bilan.annee, bilan.mois)[1])
        charges = [bilan.cout_electricite_fcfa, bilan.loyer_site_fcfa, bilan.maintenance_fcfa, bilan.frais_techniques_fcfa, bilan.autres_charges_fcfa]
        if debut_mois <= fin and fin_mois >= debut and any(montant is not None for montant in charges):
            cout_led = (cout_led or 0) + taxe_sur_periode(sum(montant or 0 for montant in charges), max(debut, debut_mois), min(fin, fin_mois))
    return {
        'taxes': sum(montant or 0 for montant in taxes) if any(montant is not None for montant in taxes) else None,
        'taxes_manquantes': taxes.count(None),
        'led': cout_led,
        'interventions': sum(montant or 0 for montant in depenses.values()) if any(montant is not None for montant in depenses.values()) else None,
    }
