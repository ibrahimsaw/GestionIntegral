from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django import forms
from django.db.models import Case, Count, Exists, F, OuterRef, Prefetch, Q, Sum, When, prefetch_related_objects
from django.utils import timezone

from inventory.models import FacePanneau, FormatSupport, Maintenance, MaintenancePurchaseOrder, Support

from .charges_faces import montant_taxe_face, regles_taxe_par_format, taxe_sur_periode, taxes_ecrans_sur_periodes
from .exploitation_models import Amortissement, ChargeExploitation, Exploitation, FactureClient
from .models import (
    Campagne, Client, EcranBilanMensuel, LigneCampagne, Reservation,
    STATUT_CONFIRMEE, STATUT_EXPIREE,
)
from .tarification import lignes_impression, tarif_par_ville


MOIS_FINANCE = (
    ('mois_01', 'Janvier'),
    ('mois_02', 'Février'),
    ('mois_03', 'Mars'),
    ('mois_04', 'Avril'),
    ('mois_05', 'Mai'),
    ('mois_06', 'Juin'),
    ('mois_07', 'Juillet'),
    ('mois_08', 'Août'),
    ('mois_09', 'Septembre'),
    ('mois_10', 'Octobre'),
    ('mois_11', 'Novembre'),
    ('mois_12', 'Décembre'),
)
PERIODES_MENSUELLES = {valeur for valeur, _ in MOIS_FINANCE}


class FiltresFinanceForm(forms.Form):
    periode = forms.ChoiceField(choices=[
        ('Périodes courantes', [
            ('mois', 'Mois en cours'),
            ('trimestre', 'Trimestre en cours'),
            ('annee', 'Année en cours'),
        ]),
        ('Mois de l’année', MOIS_FINANCE),
        ('Période personnalisée', [('personnalisee', 'Personnalisée')]),
    ], required=False)
    annee = forms.ChoiceField(required=True, label='Année')
    debut = forms.DateField(required=False, label='Du', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    fin = forms.DateField(required=False, label='Au', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    ville = forms.ChoiceField(required=False)
    categorie = forms.ChoiceField(required=False, label='Catégories')
    support = forms.ModelChoiceField(Support.objects.order_by('code'), required=False, empty_label='Tous')
    client = forms.ModelChoiceField(Client.objects.order_by('nom'), required=False, empty_label='Tous', label='Client / agence')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        annee_courante = timezone.localdate().year
        if self.is_bound and not self.data.get('annee'):
            self.data = self.data.copy()
            self.data['annee'] = str(annee_courante)
        premiere_campagne = Campagne.objects.order_by('date_debut').values_list('date_debut', flat=True).first()
        premiere_annee = min(
            premiere_campagne.year if premiere_campagne else annee_courante - 1,
            annee_courante - 1,
        )
        self.fields['annee'].choices = [
            (str(annee), str(annee))
            for annee in range(annee_courante, premiere_annee - 1, -1)
        ]
        self.fields['annee'].initial = annee_courante
        self.fields['periode'].choices = [
            ('Périodes courantes', [
                ('mois', 'Mois en cours'),
                ('trimestre', 'Trimestre en cours'),
                ('annee', 'Année en cours'),
            ]),
            ('Mois de l’année', MOIS_FINANCE),
            ('Période personnalisée', [('personnalisee', 'Personnalisée')]),
        ]
        categories = sorted(
            set(FormatSupport.objects.exclude(categorie='').values_list('categorie', flat=True)),
            key=str.casefold,
        )
        self.fields['categorie'].choices = [('', 'Toutes les catégories'), *((categorie, categorie) for categorie in categories)]
        villes = Support.objects.exclude(ville='').order_by('ville').values_list('ville', flat=True).distinct()
        self.fields['ville'].choices = [('', 'Toutes'), *((ville, ville) for ville in villes)]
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
    annee = int(filtres.get('annee') or aujourdhui.year)
    mois = aujourdhui.month
    if periode == 'personnalisee':
        return filtres['debut'], filtres['fin']
    if periode == 'annee':
        return date(annee, 1, 1), date(annee, 12, 31)
    if periode in PERIODES_MENSUELLES:
        mois_selectionne = int(periode[-2:])
        return (
            date(annee, mois_selectionne, 1),
            date(annee, mois_selectionne, monthrange(annee, mois_selectionne)[1]),
        )
    debut = mois if periode != 'trimestre' else ((mois - 1) // 3) * 3 + 1
    fin = debut + 2 if periode == 'trimestre' else mois
    return date(annee, debut, 1), date(annee, fin, monthrange(annee, fin)[1])


def campagnes_finance(filtres, inclure_annulees=False):
    campagnes = Campagne.objects.filter(est_mere=False).select_related('client', 'agence')
    if not inclure_annulees:
        campagnes = campagnes.exclude(statut=Campagne.STATUT_ANNULEE)
    client = filtres.get('client')
    if client:
        campagnes = campagnes.filter(agence=client) if client.type_entite == Client.TYPE_AGENCE else campagnes.filter(client=client)
    supports = supports_finance(filtres)
    if any(filtres.get(nom) for nom in ('ville', 'categorie', 'support')):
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
    if filtres.get('categorie'):
        codes = FormatSupport.objects.filter(categorie=filtres['categorie']).values_list('code', flat=True)
        supports = supports.annotate(format_finance=Case(
            When(type_support=Support.TYPE_ECRAN, then=F('ecran_info__cellule')), default=F('format'),
        )).filter(format_finance__in=codes)
    return supports


def montants_dossiers_partages(campagnes):
    """Répartir une seule location entre campagnes, même avec un filtre de dates."""
    from .views import recap_tarification_dossier

    dossiers = {c.exploitation_id: c.exploitation for c in campagnes
                if c.exploitation_id and c.reservation_origine_id and c.type_support == 'panneau'}
    prefetch_related_objects(list(dossiers.values()), 'campagnes', 'demande__faces_souhaitees__support')
    montants = {}
    for dossier in dossiers.values():
        groupe = [c for c in dossier.campagnes.all()
                  if not c.est_mere and c.statut not in (Campagne.STATUT_ANNULEE, Campagne.STATUT_BROUILLON)]
        if len(groupe) < 2 or len({c.reservation_origine_id for c in groupe}) != 1:
            continue
        if any(c.type_support != 'panneau' for c in groupe) or dossier.demande.configuration_ecran:
            continue
        recap = recap_tarification_dossier(dossier.demande, groupe)
        if not recap['tarifs_lignes']:
            continue
        durees = {c.pk: (c.date_fin - c.date_debut).days + 1 for c in groupe}
        jours = sum(durees.values())
        if min(durees.values()) <= 0:
            continue
        reste, dernier = recap['total_faces'], max(durees)
        for pk in sorted(durees):
            part = (recap['total_faces'] * durees[pk] / jours).quantize(Decimal('0.01'))
            if pk == dernier:
                part = reste
            reste -= part
            montants[pk] = part + recap['pose_par_campagne'] + recap['impression_par_campagne']
    return montants


def montant_reservation_finance(reservation, supports=None):
    if supports is None:
        return reservation.montant_total()
    lignes = [ligne for ligne in reservation.lignes.all() if ligne.support_id in supports]
    total = sum((ligne.montant_total or Decimal('0') for ligne in lignes), Decimal('0'))
    groupes = {(ligne.support.ville, f'parc:{ligne.support.format or ""}') for ligne in lignes}
    total += sum(
        (article['total'] for ville, code in groupes
         for article in lignes_impression(reservation.frais_faces_par_format, ville, code)),
        Decimal('0'),
    )
    return total.quantize(Decimal('0.01'))


def valeurs_contrats_ecran(aujourdhui):
    """Répartit le montant de chaque contrat entre ses campagnes écran, au prorata des spots.

    Contrat en cours : un spot vaut montant / quota (ou / spots programmés s'ils dépassent le quota).
    Contrat terminé : le montant entier est réparti sur les spots programmés.
    """
    campagnes = defaultdict(list)
    contrats = {}
    for campagne in Campagne.objects.filter(
        est_mere=False, type_support='ecran', contrat__montant__gt=0,
    ).exclude(statut__in=[Campagne.STATUT_ANNULEE, Campagne.STATUT_BROUILLON]).select_related('contrat'):
        contrats[campagne.contrat_id] = campagne.contrat
        campagnes[campagne.contrat_id].append((campagne.pk, Decimal(str(campagne.calculer_nombre_spots()))))
    valeurs = {}
    for contrat_id, lignes in campagnes.items():
        contrat = contrats[contrat_id]
        total = sum(spots for _, spots in lignes)
        base = total if contrat.date_fin < aujourdhui else max(total, Decimal(contrat.nb_spots))
        for pk, spots in lignes:
            valeurs[pk] = contrat.montant * spots / base if base else Decimal('0')
    return valeurs


def valeur_campagne(campagne, valeurs_contrats):
    """Montant d'une campagne : part du contrat si son montant est saisi, sinon ses tarifs."""
    if campagne.pk in valeurs_contrats and not any(
        (campagne.prix, campagne.prix_affichage, campagne.prix_impression)
    ) and campagne.prix_global is None:
        return valeurs_contrats[campagne.pk]
    return campagne.montant_total() + campagne.montant_total_affichage() + campagne.montant_total_impression()


def activite_finance(
    campagnes, debut, fin, aujourdhui, reservations=(), supports_reservation=None,
    date_reference=None,
):
    """Valorise la diffusion au prorata des dates des campagnes.

    Retourne les totaux, les clients classés par CA cumulé (liste complète), l'évolution
    mensuelle et la valeur de chaque campagne sur la période (utile à l'analyse par support).
    """
    annee = fin.year
    debut_annee, fin_annee = date(annee, 1, 1), date(annee, 12, 31)
    reference = min(fin, date_reference or aujourdhui)
    totaux = {'periode': Decimal('0'), 'cumule': Decimal('0'), 'securise': Decimal('0')}
    clients = defaultdict(lambda: Decimal('0'))
    evolution = {mois: Decimal('0') for mois in range(1, 13)}
    par_campagne = {}
    cumuls_campagnes = []
    pertinentes = campagnes.select_related('exploitation__demande').filter(
        date_debut__lte=max(fin, fin_annee), date_fin__gte=min(debut, debut_annee),
    ).exclude(statut=Campagne.STATUT_BROUILLON)
    partages = montants_dossiers_partages(pertinentes)
    valeurs_contrats = valeurs_contrats_ecran(aujourdhui)
    for campagne in pertinentes:
        jours_campagne = (campagne.date_fin - campagne.date_debut).days + 1
        if jours_campagne <= 0:
            continue
        montant = partages.get(campagne.pk)
        if montant is None:
            montant = valeur_campagne(campagne, valeurs_contrats)
        prix_jour = montant / jours_campagne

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
            cumuls_campagnes.append((campagne, cumule))
        for mois in evolution:
            evolution[mois] += valoriser(date(annee, mois, 1), min(reference, date(annee, mois, monthrange(annee, mois)[1])))
    reservations = [
        reservation for reservation in reservations
        if reservation.statut in (STATUT_CONFIRMEE, STATUT_EXPIREE)
        and not any(
            campagne.statut not in (Campagne.STATUT_ANNULEE, Campagne.STATUT_BROUILLON)
            for campagne in reservation.campagnes_issues.all()
        )
    ]
    for reservation in reservations:
        premier = reservation.date_debut.date()
        dernier = reservation.date_fin.date()
        jours_reservation = (dernier - premier).days + 1
        if jours_reservation <= 0:
            continue
        montant = montant_reservation_finance(reservation, supports_reservation)
        prix_jour = montant / jours_reservation

        def valoriser_reservation(date_debut, date_fin):
            jours = (min(dernier, date_fin) - max(premier, date_debut)).days + 1
            return prix_jour * max(0, jours)

        totaux['periode'] += valoriser_reservation(debut, reference)
        cumule = valoriser_reservation(debut_annee, reference)
        totaux['cumule'] += cumule
        totaux['securise'] += valoriser_reservation(debut_annee, fin_annee)
        if cumule:
            clients[reservation.client] += cumule
        for mois in evolution:
            evolution[mois] += valoriser_reservation(
                date(annee, mois, 1), min(reference, date(annee, mois, monthrange(annee, mois)[1])),
            )
    classement = sorted(clients.items(), key=lambda ligne: ligne[1], reverse=True)
    maximum = max(evolution.values()) or Decimal('1')
    courbe = [(date(annee, mois, 1), montant, int(montant * 100 / maximum)) for mois, montant in evolution.items()]
    return totaux, classement, courbe, par_campagne, cumuls_campagnes


def repartir_pipeline_par_mois(lignes, annee):
    """Répartit chaque estimation commerciale sur les mois prévus de son année."""
    montants = {mois: Decimal('0') for mois in range(1, 13)}
    debut_annee, fin_annee = date(annee, 1, 1), date(annee, 12, 31)
    for montant, debut, fin in lignes:
        debut, fin = max(debut, debut_annee), min(fin, fin_annee)
        jours_annee = (fin - debut).days + 1
        if jours_annee <= 0:
            continue
        montant = Decimal(str(montant))
        mois_eligibles = []
        for mois in range(debut.month, fin.month + 1):
            premier = max(debut, date(annee, mois, 1))
            dernier = min(fin, date(annee, mois, monthrange(annee, mois)[1]))
            jours = (dernier - premier).days + 1
            mois_eligibles.append((mois, jours))
        restant = montant
        for mois, jours in mois_eligibles[:-1]:
            part = montant * jours / jours_annee
            montants[mois] += part
            restant -= part
        mois_final, _ = mois_eligibles[-1]
        montants[mois_final] += restant
    return montants


def comparaison_ca_annuelle(evolution_actuelle, evolution_precedente, mois_reference):
    """Construit les comparaisons mensuelles et cumulées entre deux années."""
    courant = {date_mois.month: montant for date_mois, montant, _ in evolution_actuelle}
    precedent = {
        date_mois.month: montant for date_mois, montant, _ in evolution_precedente
    }
    zero = Decimal('0')
    ca_mois_actuel = courant.get(mois_reference, zero)
    ca_mois_precedent = precedent.get(mois_reference, zero)
    ca_cumule_actuel = sum(
        (montant for mois, montant in courant.items() if mois <= mois_reference),
        zero,
    )
    ca_cumule_precedent = sum(
        (montant for mois, montant in precedent.items() if mois <= mois_reference),
        zero,
    )

    def taux_realisation(actuel, reference):
        return actuel * 100 / reference if reference else None

    def progression(taux):
        return min(max(taux, 0), 100) if taux is not None else 0

    taux_mois = taux_realisation(ca_mois_actuel, ca_mois_precedent)
    taux_cumule = taux_realisation(ca_cumule_actuel, ca_cumule_precedent)
    maximum = max([*courant.values(), *precedent.values()], default=zero)

    def montant_graphique(montant):
        if not montant:
            return '—'
        montant = Decimal(montant)
        if abs(montant) >= Decimal('1000000'):
            return f"{(montant / Decimal('1000000')).quantize(Decimal('0.1'))} M".replace('.', ',')
        if abs(montant) >= Decimal('1000'):
            return f"{(montant / Decimal('1000')).quantize(Decimal('1'))} k"
        return f'{montant.quantize(Decimal("1"))}'

    graphique = []
    for mois in range(1, 13):
        actuel = courant.get(mois, zero)
        reference = precedent.get(mois, zero)
        graphique.append({
            'mois': date(2000, mois, 1),
            'ca_actuel': actuel,
            'ca_precedent': reference,
            'ca_actuel_court': montant_graphique(actuel),
            'ca_precedent_court': montant_graphique(reference),
            'hauteur_actuel': actuel * 100 / maximum if maximum else 0,
            'hauteur_precedent': reference * 100 / maximum if maximum else 0,
        })

    return {
        'ca_mois_actuel': ca_mois_actuel,
        'ca_mois_precedent': ca_mois_precedent,
        'taux_mois': taux_mois,
        'progression_mois': progression(taux_mois),
        'ecart_mois': ca_mois_actuel - ca_mois_precedent,
        'ca_cumule_actuel': ca_cumule_actuel,
        'ca_cumule_precedent': ca_cumule_precedent,
        'taux_cumule': taux_cumule,
        'progression_cumule': progression(taux_cumule),
        'ecart_cumule': ca_cumule_actuel - ca_cumule_precedent,
        'ca_annuel_actuel': sum(courant.values(), zero),
        'ca_annuel_precedent': sum(precedent.values(), zero),
        'graphique_mensuel': graphique,
    }


def ligne_rentabilite(libelle, ca, charges):
    resultat = ca - charges if charges is not None else None
    return {'libelle': libelle, 'ca': ca, 'charges': charges, 'resultat': resultat,
            'marge': resultat * 100 / ca if resultat is not None and ca else None}


def repartir_pondere(montant, entrees):
    """Répartit un montant selon les valeurs réelles, avec la quantité en repli."""
    if not entrees:
        return []
    poids = [max(Decimal('0'), entree['poids']) for entree in entrees]
    if not sum(poids):
        poids = [max(Decimal('0'), entree['quantite']) for entree in entrees]
    if not sum(poids):
        poids = [Decimal('1')] + [Decimal('0')] * (len(entrees) - 1)

    montant = Decimal(str(montant))
    total_poids = sum(poids)
    restant = montant
    repartition = []
    for entree, poids_entree in zip(entrees[:-1], poids[:-1]):
        part = montant * poids_entree / total_poids
        repartition.append((entree, part))
        restant -= part
    repartition.append((entrees[-1], restant))
    return repartition


def repartitions_ca(
    cumuls_campagnes, charges_campagnes, charges_support=None,
    reservations=(), date_reference=None, supports_reservation=None,
):
    """Répartit le CA et les charges selon la valeur réelle des lignes de campagne."""
    from .views import build_support_rows

    charges_support = charges_support or {}
    support_ids_charges = {
        support_id
        for charges_par_support in charges_support.values()
        for support_id in charges_par_support
    }
    supports_charges = {
        support.pk: support
        for support in Support.objects.filter(pk__in=support_ids_charges).select_related('ecran_info')
    }
    lignes = LigneCampagne.objects.filter(
        campagne_id__in=[campagne.pk for campagne, _ in cumuls_campagnes],
    ).select_related(
        'face__support', 'support__ecran_info', 'emplacement__support_installe', 'emplacement__marche',
    )
    lignes_campagne = defaultdict(list)
    for ligne in lignes:
        lignes_campagne[ligne.campagne_id].append(ligne)

    codes = set()
    for campagne, _ in cumuls_campagnes:
        for ligne in lignes_campagne[campagne.pk]:
            support = ligne.face.support if ligne.face_id else ligne.support
            if support:
                codes.add(support.format or '')
                if support.type_support == Support.TYPE_ECRAN and hasattr(support, 'ecran_info'):
                    codes.add(support.ecran_info.cellule or '')
        codes.update(panneau.get('format', '') for panneau in campagne.panneaux_confreres)
    reservations = [
        reservation for reservation in reservations
        if reservation.statut in (STATUT_CONFIRMEE, STATUT_EXPIREE)
        and not any(
            campagne.statut not in (Campagne.STATUT_ANNULEE, Campagne.STATUT_BROUILLON)
            for campagne in reservation.campagnes_issues.all()
        )
    ]
    for reservation in reservations:
        for ligne in reservation.lignes.all():
            if supports_reservation is None or ligne.support_id in supports_reservation:
                codes.add(ligne.support.format or '')
        codes.update(panneau.get('format', '') for panneau in reservation.panneaux_confreres_reserves)

    for support in supports_charges.values():
        codes.add(support.format or '')
        if support.type_support == Support.TYPE_ECRAN and hasattr(support, 'ecran_info'):
            codes.add(support.ecran_info.cellule or '')
    categories_par_code = defaultdict(set)
    categories_par_dimensions = defaultdict(set)
    for format_support in FormatSupport.objects.filter(Q(code__in=codes) | Q(dimensions__in=codes)):
        categorie = (format_support.categorie or '').strip() or 'Non renseignée'
        categories_par_code[format_support.code].add(categorie)
        categories_par_dimensions[format_support.dimensions].add(categorie)
    par_ville = defaultdict(Decimal)
    par_categorie = defaultdict(Decimal)
    par_support = defaultdict(Decimal)
    axes = {'support': par_support, 'categorie': par_categorie, 'ville': par_ville, 'client': defaultdict(Decimal)}
    charges_axes = {cle: defaultdict(Decimal) for cle in axes}
    commandes = []
    villes_affichees = {}

    def ville_finance(ville, confrere=False):
        if confrere:
            return 'Confrères'
        nom = ' '.join(str(ville or '').split())
        if not nom:
            return 'Non renseignée'
        return villes_affichees.setdefault(nom.casefold(), nom)

    for campagne, montant in cumuls_campagnes:
        campagne_lignes = lignes_campagne[campagne.pk]
        if campagne.type_support == 'ecran':
            for ligne in campagne_lignes:
                ligne.spots_calcules = ligne.calculer_spots()
        support_rows, totaux = build_support_rows(campagne, campagne_lignes)
        entrees = []

        def ajouter_entree(support, poids, quantite, face=None, ville=None, format_code=None, libelle=None):
            est_confrere = not support and (format_code or '').startswith('confrere:')
            if support:
                format_support = format_code or support.format or ''
                if support.type_support == Support.TYPE_ECRAN and hasattr(support, 'ecran_info'):
                    format_support = format_code or support.ecran_info.cellule or format_support
                ville_support = (ville if ville is not None else support.ville) or ''
                nom_support = f'{support.code} · {support.nom}'
            else:
                format_support = format_code or ''
                ville_support = ville or ''
                nom_support = libelle or 'Support non renseigné'
            ville_support = ville_finance(ville_support, est_confrere)
            if face:
                nom_support = f'{nom_support} · Face {face.label}'
            format_categorie = format_support.split(':', 1)[1] if format_support.startswith('confrere:') else format_support
            categories_format = categories_par_code.get(format_categorie)
            if not categories_format:
                categories_format = categories_par_dimensions.get(format_categorie, set())
            est_ecran = support and support.type_support == Support.TYPE_ECRAN
            if est_ecran:
                categories_ecran = {categorie for categorie in categories_format if categorie.casefold() in {'ecran', 'écran'}}
                if categories_ecran:
                    categories_format = categories_ecran
            else:
                categories_format = {
                    categorie for categorie in categories_format
                    if categorie.casefold() not in {'ecran', 'écran'}
                }
            categorie = next(iter(sorted(categories_format)), 'Non renseignée')
            entrees.append({
                'support': nom_support,
                'support_id': support.pk if support else None,
                'categorie': categorie,
                'ville': ville_support.strip() or 'Non renseignée',
                'poids': Decimal(str(poids)),
                'quantite': Decimal(str(quantite)),
            })

        for row in support_rows:
            support = row['support']
            if campagne.type_support == 'marche':
                lignes_marche = row['lignes']
                poids_unitaire = row['total_support'] / len(lignes_marche) if lignes_marche else Decimal('0')
                for ligne in lignes_marche:
                    emplacement = ligne.emplacement
                    support_installe = emplacement.support_installe
                    if support_installe:
                        ajouter_entree(
                            support_installe, poids_unitaire, 1,
                        )
                    else:
                        ajouter_entree(
                            None, poids_unitaire, 1,
                            ville=support.ville, libelle=f'{support.nom} · {emplacement.code}',
                        )
            elif row['faces']:
                poids_face = row['total_support'] / len(row['faces'])
                for face in row['faces']:
                    ajouter_entree(support, poids_face, 1, face=face)
            else:
                ajouter_entree(support, row['total_support'], row['quantite'])

        for confrere in totaux['lignes_confreres']:
            ajouter_entree(
                None, confrere['total_support'], confrere['nombre_faces'],
                ville=confrere.get('ville'), format_code=f"confrere:{confrere['format']}",
                libelle=confrere.get('reference') or 'Support confrère non renseigné',
            )

        if not entrees:
            ajouter_entree(None, 1, 1, libelle='Support non renseigné')

        charges = charges_campagnes.get(campagne.pk)
        charges_directes = charges_support.get(campagne.pk, {})
        support_ids_campagne = {entree['support_id'] for entree in entrees}
        for support_id in charges_directes.keys() - support_ids_campagne:
            support = supports_charges.get(support_id)
            if support:
                ajouter_entree(support, 0, 0)

        repartition_ca = repartir_pondere(montant, entrees)
        charges_par_entree = defaultdict(Decimal)
        total_charges_directes = Decimal('0')
        for support_id, charge_directe in charges_directes.items():
            entrees_support = [entree for entree in entrees if entree['support_id'] == support_id]
            if entrees_support:
                for entree, montant_direct in repartir_pondere(charge_directe, entrees_support):
                    charges_par_entree[id(entree)] += montant_direct
                total_charges_directes += Decimal(str(charge_directe))
        charges_communes = Decimal(str(charges or 0)) - total_charges_directes
        repartition_charges_communes = repartir_pondere(charges_communes, entrees) if charges is not None else []
        charges_communes_par_entree = {
            id(entree): montant_commun
            for entree, montant_commun in repartition_charges_communes
        }
        for entree, montant_entree in repartition_ca:
            for axe in ('support', 'categorie', 'ville'):
                axes[axe][entree[axe]] += montant_entree
                if charges is not None:
                    charges_axes[axe][entree[axe]] += (
                        charges_par_entree[id(entree)] + charges_communes_par_entree[id(entree)]
                    )
        axes['client'][campagne.client] += montant
        if charges is not None:
            charges_axes['client'][campagne.client] += charges
        if campagne.exploitation and campagne.exploitation.reference_bc_client:
            commandes.append({
                **ligne_rentabilite(campagne.exploitation.reference_bc_client, montant, charges),
                'client': campagne.client, 'campagne_id': campagne.pk,
            })

    if date_reference:
        debut_annee = date(date_reference.year, 1, 1)
        for reservation in reservations:
            montant_total = montant_reservation_finance(reservation, supports_reservation)
            premier = reservation.date_debut.date()
            dernier = reservation.date_fin.date()
            jours_total = (dernier - premier).days + 1
            jours_cumules = (min(dernier, date_reference) - max(premier, debut_annee)).days + 1
            if montant_total <= 0 or jours_total <= 0 or jours_cumules <= 0:
                continue
            montant = montant_total * min(jours_cumules, jours_total) / jours_total
            lignes_reservation = [
                ligne for ligne in reservation.lignes.all()
                if supports_reservation is None or ligne.support_id in supports_reservation
            ]
            entrees = []
            groupes = defaultdict(list)
            for ligne in lignes_reservation:
                groupes[(ligne.support.ville, f'parc:{ligne.support.format or ""}')].append(ligne)
            poids_lignes = {}
            for (ville, code), lignes_groupe in groupes.items():
                supplement = sum(
                    (article['total'] for article in lignes_impression(
                        reservation.frais_faces_par_format, ville, code,
                    )),
                    Decimal('0'),
                ) / len(lignes_groupe)
                for ligne in lignes_groupe:
                    poids_lignes[ligne.pk] = (ligne.montant_total or Decimal('0')) + supplement
            for ligne in lignes_reservation:
                support = ligne.support
                categories = categories_par_code.get(support.format or '')
                if not categories:
                    categories = categories_par_dimensions.get(support.format or '', set())
                entrees.append({
                    'support': f'{support.code} · {support.nom} · Face {ligne.face.label}' if ligne.face_id else f'{support.code} · {support.nom}',
                    'support_id': support.pk,
                    'categorie': next(iter(sorted(categories)), 'Non renseignée'),
                    'ville': (support.ville or '').strip() or 'Non renseignée',
                    'poids': poids_lignes.get(ligne.pk, Decimal('0')),
                    'quantite': Decimal('1'),
                })
            for panneau in reservation.panneaux_confreres_reserves:
                nombre = Decimal(str(panneau.get('nombre_faces') or 0))
                if nombre <= 0:
                    continue
                format_code = panneau.get('format', '')
                code = f'confrere:{format_code}'
                ville = panneau.get('ville') or ''
                tarif = Decimal(str(tarif_par_ville(
                    reservation.tarifs_faces_effectifs(), ville, code, 0,
                ) or 0)) * reservation.multiplicateur_tarif_faces()
                frais = sum(reservation.frais_pour_format(format_code, ville))
                categories = categories_par_code.get(format_code)
                if not categories:
                    categories = categories_par_dimensions.get(format_code, set())
                entrees.append({
                    'support': panneau.get('reference') or 'Support confrère non renseigné',
                    'support_id': None,
                    'categorie': next(iter(sorted(categories)), 'Non renseignée'),
                    'ville': ville_finance(ville, confrere=True),
                    'poids': (tarif + frais) * nombre,
                    'quantite': nombre,
                })
            if not entrees:
                entrees.append({
                    'support': 'Support non renseigné', 'support_id': None,
                    'categorie': 'Non renseignée', 'ville': 'Non renseignée',
                    'poids': Decimal('1'), 'quantite': Decimal('1'),
                })
            for entree, montant_entree in repartir_pondere(montant, entrees):
                for axe in ('support', 'categorie', 'ville'):
                    axes[axe][entree[axe]] += montant_entree

    graphiques = []
    for titre, montants in (('CA par ville', par_ville), ('CA par catégorie', par_categorie)):
        tries = sorted(montants.items(), key=lambda item: (-item[1], item[0]))
        total = sum((montant for _, montant in tries), Decimal('0'))
        total_positif = sum((montant for _, montant in tries if montant > 0), Decimal('0'))
        position = Decimal('0')
        segments = []
        for libelle, montant in tries:
            part = montant * 100 / total_positif if montant > 0 else Decimal('0')
            segments.append((libelle, montant, position, part))
            position += part
        graphiques.append((titre, total, segments))
    tableaux = {
        cle: [
            ligne_rentabilite(libelle, ca, charges_axes[cle].get(libelle))
            for libelle, ca in sorted(montants.items(), key=lambda item: (-item[1], str(item[0])))
        ]
        for cle, montants in axes.items()
    }
    return graphiques, tableaux, sorted(commandes, key=lambda ligne: ligne['libelle'])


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
        'part_trois_premiers': sum(montant for _, montant in classement[:3]) * 100 / total if total else None,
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
    retards = [zero, zero, zero]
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
                retard = (reference - facture.echeance).days
                tranche = 0 if retard <= 30 else 1 if retard <= 60 else 2
                retards[tranche] += solde
            else:
                non_echues += solde
        exploitation = facture.campagne.exploitation
        if exploitation and exploitation.statut_bc_client == Exploitation.BonClient.ATTENDU:
            sans_bti += 1
    a_encaisser = echues + non_echues
    balance_agee = [
        (libelle, montant, montant * 100 / a_encaisser if a_encaisser else zero)
        for libelle, montant in zip(
            ('Non échues', 'Retard de 1 à 30 jours', 'Retard de 31 à 60 jours', 'Retard de plus de 60 jours'),
            (non_echues, *retards),
        )
    ]
    return {
        'facture': sum((f.montant for f in factures if debut <= f.date <= fin), zero),
        'encaisse': encaisse_periode,
        'a_facturer': max(zero, cumule_realise - facture_cumule),
        'a_encaisser': a_encaisser, 'balance_agee': balance_agee,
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
    ciblage = any(filtres.get(nom) for nom in ('ville', 'categorie', 'support'))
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


def taxes_municipales_inventaire(supports, debut, fin):
    """Calcule le montant complet des taxes de l'inventaire sur une période."""
    supports = supports.filter(actif=True)
    faces = FacePanneau.objects.filter(support__in=supports).select_related('support')
    regles = regles_taxe_par_format({face.support.format for face in faces})
    par_support = defaultdict(lambda: Decimal('0'))
    montants = []
    sans_regle = []
    for face in faces:
        montant = montant_taxe_face(
            regles[face.support.ville.strip().casefold(), face.support.format],
            [(debut, fin)],
        )
        montants.append(montant)
        par_support[face.support_id] += montant or 0
        if montant is None:
            sans_regle.append({'support': face.support, 'emplacement': f'Face {face.label}'})
    ecrans = {
        support.pk: support
        for support in supports.filter(ecran_info__isnull=False).select_related('ecran_info')
    }
    for pk, (_, montant) in taxes_ecrans_sur_periodes(
        ecrans, dict.fromkeys(ecrans, [(debut, fin)]),
    ).items():
        montants.append(montant)
        par_support[pk] += montant or 0
        if montant is None:
            sans_regle.append({'support': ecrans[pk], 'emplacement': 'Écran numérique'})
    total = sum((montant or 0 for montant in montants), Decimal('0'))
    sans_regle.sort(key=lambda ligne: (
        (ligne['support'].ville or '').casefold(),
        ligne['support'].code.casefold(),
        ligne['emplacement'],
    ))
    return (
        total if any(montant is not None for montant in montants) else None,
        len(sans_regle),
        par_support,
        sans_regle,
    )


def details_taxes_municipales(supports, taxes_par_support):
    """Ventile les taxes annuelles renseignÃ©es par ville et format/catÃ©gorie."""
    if not taxes_par_support:
        return []
    supports_par_id = {
        support.pk: support
        for support in Support.objects.filter(pk__in=taxes_par_support).select_related('ecran_info')
    }
    codes = {
        (support.ecran_info.cellule if support.type_support == Support.TYPE_ECRAN and hasattr(support, 'ecran_info') else support.format) or ''
        for support in supports_par_id.values()
    }
    formats = {
        format_support.code: format_support
        for format_support in FormatSupport.objects.filter(code__in=codes)
    }
    faces_par_support = dict(
        FacePanneau.objects.filter(support_id__in=taxes_par_support)
        .order_by().values('support_id').annotate(total=Count('pk'))
        .values_list('support_id', 'total')
    )
    regroupes = defaultdict(lambda: {'quantite': 0, 'montant': Decimal('0')})
    for support_id, montant in taxes_par_support.items():
        if not montant:
            continue
        support = supports_par_id.get(support_id)
        if not support:
            continue
        code = support.ecran_info.cellule if support.type_support == Support.TYPE_ECRAN and hasattr(support, 'ecran_info') else support.format
        format_support = formats.get(code or '')
        categorie = (format_support.categorie or '').strip() if format_support else ''
        categorie = categorie or (code or 'Format non renseignÃ©')
        quantite = 1 if support.type_support == Support.TYPE_ECRAN else faces_par_support.get(support_id, 0)
        cle = ((support.ville or '').strip() or 'Ville non renseignÃ©e', categorie)
        regroupes[cle]['quantite'] += quantite
        regroupes[cle]['montant'] += montant
    return [
        {'ville': ville, 'categorie': categorie, **valeurs}
        for (ville, categorie), valeurs in sorted(
            regroupes.items(), key=lambda item: (-item[1]['montant'], item[0]),
        )
    ]


def charges_inventaire(supports, debut, fin):
    supports = supports.filter(actif=True)
    par_support = defaultdict(lambda: Decimal('0'))
    total_taxes, taxes_manquantes, taxes_par_support, _ = taxes_municipales_inventaire(supports, debut, fin)
    par_support.update(taxes_par_support)
    ecrans = {support.pk: support for support in supports.filter(ecran_info__isnull=False).select_related('ecran_info')}

    depenses = Maintenance.objects.filter(
        support__in=supports,
        date_intervention__date__range=(debut, fin),
    ).select_related('equipment_operation').defer(
        'equipment_operation__order_pdf',
    ).prefetch_related(
        Prefetch(
            'purchase_orders',
            queryset=MaintenancePurchaseOrder.objects.filter(cancelled_at__isnull=True),
        )
    )
    total_interventions = Decimal('0')
    has_interventions = False
    for intervention in depenses:
        montant = intervention.depense_totale
        if montant is None:
            continue
        total_interventions += montant
        par_support[intervention.support_id] += montant
        has_interventions = True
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
    interventions = total_interventions if has_interventions else None
    led = [montant for montant in (electricite, maintenance_led, autres_led) if montant is not None]
    return {
        'taxes': total_taxes,
        'taxes_manquantes': taxes_manquantes,
        'led': sum(led) if led else None,
        'electricite': electricite, 'maintenance_led': maintenance_led, 'autres_led': autres_led,
        'interventions': interventions,
        'par_support': par_support,
    }


def date_charge_prestation(bon):
    """Date de réalisation, prévue ou d'émission utilisée pour rattacher une prestation à un mois."""
    return bon.termine_le or bon.prevu_le or (bon.emis_le.date() if bon.emis_le else None)


def prestations_sur_periode(bons, debut, fin):
    montants = {'impression': Decimal('0'), 'pose': Decimal('0')}
    commandes = bons.filter(emis_le__isnull=False).filter(
        Q(termine_le__range=(debut, fin))
        | Q(termine_le__isnull=True, prevu_le__range=(debut, fin))
        | Q(termine_le__isnull=True, prevu_le__isnull=True, emis_le__date__range=(debut, fin))
    ).defer('pdf').prefetch_related('lignes')
    for bon in commandes:
        montants[bon.nature] += bon.total
    return montants


def prestations_par_mois(bons, annee, reference):
    """Montants des prestations rattachés au mois prévu ou réalisé."""
    mois = {numero: {'impression': Decimal('0'), 'pose': Decimal('0')} for numero in range(1, 13)}
    debut, fin = date(annee, 1, 1), min(reference, date(annee, 12, 31))
    commandes = bons.filter(emis_le__isnull=False).filter(
        Q(termine_le__range=(debut, fin))
        | Q(termine_le__isnull=True, prevu_le__range=(debut, fin))
        | Q(termine_le__isnull=True, prevu_le__isnull=True, emis_le__date__range=(debut, fin))
    ).defer('pdf').prefetch_related('lignes')
    for bon in commandes:
        date_charge = date_charge_prestation(bon)
        if date_charge is not None:
            mois[date_charge.month][bon.nature] += bon.total
    return mois


def composer_charges(inventaire, prestations, manuelles, taxes_municipales_annuelles=None):
    """Les huit rubriques de la maquette, le total et les résultats avant et après amortissements."""
    inventaire = inventaire or {}
    rubriques = [
        (
            'Taxes municipales annuelles' if taxes_municipales_annuelles is not None else 'Taxes municipales',
            taxes_municipales_annuelles if taxes_municipales_annuelles is not None else inventaire.get('taxes'),
        ),
        ('Amortissements', manuelles['amortissements']),
        ('Impression', prestations['impression']),
        ('Pose', prestations['pose']),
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
        'hors_amortissements': total - Decimal(manuelles['amortissements']),
    }


def rentabilite(ca, charges):
    avant = ca - (charges['total'] - charges['amortissements'])
    apres = ca - charges['total']
    return {
        'avant': avant, 'apres': apres,
        'marge_avant': (avant * 100 / ca).quantize(Decimal('0.1')) if ca else None,
        'marge_apres': (apres * 100 / ca).quantize(Decimal('0.1')) if ca else None,
    }


def evolution_mensuelle(evolution_ca, calculer_charges, reference, previsions_mensuelles=None):
    """CA, charges et résultat mensuels, avec prévisions pour les mois non clos."""
    previsions_mensuelles = previsions_mensuelles or {}
    lignes = []
    for mois, ca, _ in evolution_ca:
        debut, fin = mois, mois.replace(day=monthrange(mois.year, mois.month)[1])
        prevision = (
            previsions_mensuelles.get(mois.month)
            if mois.year == reference.year and mois.month >= reference.month else None
        )
        if prevision is not None:
            ca = prevision['ca']
            charges = calculer_charges(mois.month, debut, fin)
        else:
            charges = calculer_charges(mois.month, debut, min(fin, reference)) if debut <= reference else Decimal('0')
        lignes.append({
            'mois': mois, 'ca': ca, 'charges': charges, 'resultat': ca - charges,
            'est_prevision': prevision is not None,
        })
    maximum = max([
        max(ligne['ca'], ligne['charges'], abs(ligne['resultat']))
        for ligne in lignes
    ] + [Decimal('1')])
    for ligne in lignes:
        for cle in ('ca', 'charges'):
            ligne[f'{cle}_part'] = int(max(ligne[cle], Decimal('0')) * 100 / maximum)
        ligne['resultat_part'] = int(abs(ligne['resultat']) * 100 / maximum)
        ligne['resultat_negatif'] = ligne['resultat'] < 0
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
