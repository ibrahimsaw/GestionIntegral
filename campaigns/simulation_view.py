"""
SimulationCampagneEcranView — v3
================================
Le calcul est délégué à `campaigns/simulation_engine.py` (Python pur, testé).
Cette vue ne fait que : valider le formulaire, résoudre écrans/dates, appeler le
moteur, puis préparer le contexte du template.

Deux modes :
  A) Paramètres libres  -> calcul direct (1 ou 2 blocs)
  B) Objectif de spots  -> scénarios (fréquence x tranche x jours x écrans) à ±5 %

Champ nb_jours co-existe avec date_debut/date_fin :
  - nb_jours seul          -> simulation pure (date de début = aujourd'hui)
  - date_debut + nb_jours  -> date_fin calculée automatiquement
  - date_debut + date_fin  -> nb_jours calculé automatiquement
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from urllib.parse import parse_qs, urlencode, urlsplit

from django import forms
from django.contrib import messages
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import FormView

from inventory.models import Support
from campaigns.models import (
    Campagne, Client, Contrat, DemandeReservation, DUREE_CHOICES,
    FREQUENCE_CHOICES, LigneCampagne,
)
from campaigns import simulation_engine as eng
from campaigns.simulation_engine import Bloc, TrancheError

logger = logging.getLogger(__name__)

# Fréquences disponibles (secondes) — multiples de 60 uniquement
FREQUENCES_DISPONIBLES: list[int] = sorted({f for f, _ in FREQUENCE_CHOICES if f % 60 == 0})
TOLERANCE = eng.TOLERANCE


# ─────────────────────────────────────────────────────────────────────────────
#  FORMULAIRE
# ─────────────────────────────────────────────────────────────────────────────

class SimulationCampagneEcranForm(forms.Form):

    duree_passage = forms.ChoiceField(
        label="Durée du spot (s)",
        choices=DUREE_CHOICES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    date_debut = forms.DateField(
        label="Date de début", required=False,
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )
    date_fin = forms.DateField(
        label="Date de fin", required=False,
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )
    nb_jours = forms.IntegerField(
        label="Nombre de jours", required=False, min_value=1, max_value=eng.MAX_JOURS,
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "Ex : 30"}),
        help_text="Seul, avec date_debut, ou avec date_fin. L'autre champ est calculé.",
    )

    frequence = forms.ChoiceField(
        label="Fréquence",
        choices=[("", "— Libre (propositions) —")] + FREQUENCE_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    tranches_horaires = forms.CharField(
        label="Tranches horaires principales", required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Ex : 08:00-12:00,14:00-18:00"}),
        help_text="Tranche principale à utiliser. Laissez vide pour laisser la simulation proposer des tranches.",
    )

    tranches_horaires_alternatives = forms.CharField(
        label="Créneaux à tester (mode Propositions)", required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Ex : 08:00-10:00,16:00-20:00"}),
        help_text=(
            "Actif UNIQUEMENT si « Tranches horaires principales » est vide et qu'un objectif "
            "de spots est renseigné. Chaque plage séparée par une virgule est testée séparément."
        ),
    )

    jours_ajout = forms.IntegerField(
        label="Jours supplémentaires à ajouter", required=False, initial=0,
        min_value=0, max_value=eng.MAX_JOURS,
        widget=forms.NumberInput(attrs={"class": "form-control", "min": 0}),
        help_text="Ajoute des jours à la période pour augmenter le volume total de spots.",
    )
    frequence_jours_ajout = forms.ChoiceField(
        label="Fréquence pour les jours ajoutés",
        choices=[("", "— idem principale —")] + FREQUENCE_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
        help_text="Fréquence à utiliser sur les jours supplémentaires.",
    )
    tranches_horaires_jours_ajout = forms.CharField(
        label="Tranches horaires pour les jours ajoutés", required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Ex : 08:00-12:00"}),
        help_text="Tranche spécifique aux jours supplémentaires.",
    )
    ecrans_jours_ajout = forms.ModelMultipleChoiceField(
        label="Écrans pour les jours ajoutés",
        queryset=Support.objects.filter(type_support="ecran", actif=True).order_by("code"),
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "list-unstyled"}),
        help_text="Sélectionnez les écrans à utiliser uniquement pour les jours ajoutés.",
    )

    heure_debut_diffusion = forms.TimeField(
        label="Heure de début de diffusion", required=False,
        widget=forms.TimeInput(attrs={"type": "time", "class": "form-control"}),
        help_text="Ex : 08:00",
    )
    duree_diffusion_heures = forms.DecimalField(
        label="Durée de diffusion (heures)", required=False,
        min_value=0.25, max_digits=4, decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.25", "placeholder": "Ex : 4 ou 4.5"}),
        help_text="Nombre d'heures à partir de l'heure de début (ex : 4.5 = 4h30).",
    )

    nombre_visuels = forms.IntegerField(
        label="Nombre de visuels", required=False, initial=1, min_value=1, max_value=20,
        widget=forms.NumberInput(attrs={"class": "form-control", "min": 1}),
        help_text="Par défaut : 1. Le calcul des spots l’intègre automatiquement.",
    )
    chiffre_affaires_cible = forms.DecimalField(
        label="Chiffre d’affaires cible (FCFA)",
        required=False,
        min_value=Decimal("0.01"),
        max_digits=14,
        decimal_places=2,
        widget=forms.NumberInput(attrs={
            "class": "form-control",
            "min": "0.01",
            "step": "0.01",
            "inputmode": "decimal",
            "placeholder": "Ex : 135000",
        }),
    )
    prix_unitaire_spot = forms.DecimalField(
        label="Prix unitaire par spot (FCFA)",
        required=False,
        initial=Decimal("100"),
        min_value=Decimal("0.01"),
        max_digits=14,
        decimal_places=2,
        widget=forms.NumberInput(attrs={
            "class": "form-control",
            "min": "0.01",
            "step": "0.01",
            "inputmode": "decimal",
            "placeholder": "Ex : 125",
        }),
    )
    mode_chiffre_affaires = forms.ChoiceField(
        label="Chiffre d’affaires à retenir pour la campagne",
        choices=(
            ("estime", "Chiffre d’affaires estimé selon la simulation"),
            ("cible", "Chiffre d’affaires cible saisi"),
        ),
        required=False,
        initial="estime",
        widget=forms.HiddenInput(),
    )

    ecrans = forms.ModelMultipleChoiceField(
        label="Écrans ciblés",
        queryset=Support.objects.filter(type_support="ecran", actif=True).order_by("code"),
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "list-unstyled"}),
        help_text="Sélectionnez les écrans concernés par cette simulation.",
    )
    nb_ecrans_cible = forms.IntegerField(
        label="Nombre d’écrans", required=False, min_value=1,
        widget=forms.NumberInput(attrs={"class": "form-control", "min": 1, "placeholder": "Automatique"}),
        help_text="Laissez vide pour comparer plusieurs nombres d’écrans actifs du parc.",
    )

    nb_spots_cible = forms.IntegerField(
        label="Objectif de spots par écran", required=False, min_value=1,
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "Ex : 4000"}),
        help_text="À utiliser à la place de l’objectif total.",
    )
    nb_spots_cible_total = forms.IntegerField(
        label="Objectif total de spots", required=False, min_value=1,
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "Ex : 4500"}),
        help_text="Nombre global pour tous les écrans sélectionnés.",
    )

    # ── Validation ───────────────────────────────────────────────────────────
    def _normaliser_tranche(self, champ: str, valeur: str | None):
        """Valide + fusionne une tranche. Retourne la chaîne normalisée, ou None en cas d'erreur."""
        if not valeur or not valeur.strip():
            return None
        try:
            plages = eng.parser_tranches(valeur)
        except TrancheError as exc:
            self.add_error(champ, str(exc))
            return None
        if not plages:
            self.add_error(champ, "Format invalide — ex : 08:00-12:00,14:00-18:00")
            return None
        return eng.formater_tranches(plages)

    def clean(self):
        data = super().clean()

        chiffre_affaires = data.get("chiffre_affaires_cible")
        prix_unitaire = data.get("prix_unitaire_spot")
        mode_chiffre_affaires = data.get("mode_chiffre_affaires") or "estime"
        data["mode_chiffre_affaires"] = mode_chiffre_affaires
        if mode_chiffre_affaires == "cible" and chiffre_affaires is None:
            self.add_error(
                "chiffre_affaires_cible",
                "Saisissez un chiffre d’affaires cible pour le retenir sur la campagne.",
            )
        if (
            mode_chiffre_affaires != "cible"
            and chiffre_affaires is not None
            and prix_unitaire is not None
        ):
            if data.get("nb_spots_cible") is not None:
                self.add_error(
                    "nb_spots_cible",
                    "Le chiffre d’affaires et le prix unitaire déterminent l’objectif total, pas l’objectif par écran.",
                )
            else:
                objectif_total = int(
                    (chiffre_affaires / prix_unitaire).to_integral_value(rounding=ROUND_FLOOR)
                )
                if objectif_total < 1:
                    self.add_error(
                        "chiffre_affaires_cible",
                        "Le chiffre d’affaires doit permettre de financer au moins un spot.",
                    )
                else:
                    data["nb_spots_cible_total"] = objectif_total
        elif (
            mode_chiffre_affaires != "cible"
            and chiffre_affaires is None
            and prix_unitaire is not None
            and data.get("nb_spots_cible_total") is not None
        ):
            data["chiffre_affaires_cible"] = (
                prix_unitaire * Decimal(data["nb_spots_cible_total"])
            ).quantize(Decimal("0.01"))

        if data.get("nb_spots_cible") is not None and data.get("nb_spots_cible_total") is not None:
            self.add_error("nb_spots_cible_total", "Renseignez l’objectif par écran ou l’objectif total, pas les deux.")
        if data.get("ecrans") and data.get("nb_ecrans_cible") is not None:
            self.add_error("nb_ecrans_cible", "Cochez des écrans ou saisissez un nombre, pas les deux.")

        d_debut, d_fin, nb_jours = data.get("date_debut"), data.get("date_fin"), data.get("nb_jours")
        has_target = data.get("nb_spots_cible") is not None or data.get("nb_spots_cible_total") is not None
        jours_principal = int(nb_jours or 0)

        # ── Période principale ──
        if d_debut and d_fin:
            if d_fin < d_debut:
                raise forms.ValidationError("La date de fin doit être après la date de début.")
            data["nb_jours"] = (d_fin - d_debut).days + 1
            if data["nb_jours"] > eng.MAX_JOURS:
                raise forms.ValidationError(f"La période ne peut pas dépasser {eng.MAX_JOURS} jours.")
        elif d_debut and nb_jours:
            data["date_fin"] = d_debut + timedelta(days=jours_principal - 1)
        elif d_fin and nb_jours:
            data["date_debut"] = d_fin - timedelta(days=jours_principal - 1)
        elif nb_jours:
            data["nb_jours"] = jours_principal
        elif not has_target:
            raise forms.ValidationError(
                "Renseignez au moins une période ou un objectif de spots pour lancer la recherche."
            )
        else:
            data["nb_jours"] = None

        # ── Heure de début + durée -> tranche (en minutes entières) ──
        heure_debut = data.get("heure_debut_diffusion")
        duree_h = data.get("duree_diffusion_heures")
        tranches = (data.get("tranches_horaires") or "").strip()

        if heure_debut and duree_h and not tranches:
            debut_min = heure_debut.hour * 60 + heure_debut.minute
            fin_min = debut_min + int(round(float(duree_h) * 60))
            if debut_min < eng.OUVERTURE_MIN:
                self.add_error("heure_debut_diffusion",
                               f"La diffusion commence à {eng.minutes_vers_hhmm(eng.OUVERTURE_MIN)} au plus tôt.")
            elif fin_min > eng.FERMETURE_MIN:
                self.add_error(
                    "duree_diffusion_heures",
                    f"La diffusion dépasserait {eng.minutes_vers_hhmm(eng.FERMETURE_MIN)} "
                    f"(fin calculée : {eng.minutes_vers_hhmm(fin_min)}). Réduisez la durée ou avancez l'heure de début.",
                )
            else:
                tranches = f"{eng.minutes_vers_hhmm(debut_min)}-{eng.minutes_vers_hhmm(fin_min)}"
                data["tranches_horaires"] = tranches
        elif (heure_debut and not duree_h) or (duree_h and not heure_debut):
            self.add_error(
                "duree_diffusion_heures" if heure_debut else "heure_debut_diffusion",
                "Renseignez à la fois l'heure de début ET la durée pour générer une tranche.",
            )

        if data.get("frequence_jours_ajout") == "":
            data["frequence_jours_ajout"] = data.get("frequence")

        # ── Normalisation / fusion des tranches ──
        if tranches:
            norm = self._normaliser_tranche("tranches_horaires", tranches)
            if norm:
                data["tranches_horaires"] = norm
        if data.get("tranches_horaires_jours_ajout"):
            norm = self._normaliser_tranche("tranches_horaires_jours_ajout", data["tranches_horaires_jours_ajout"])
            if norm:
                data["tranches_horaires_jours_ajout"] = norm

        alternatives = data.get("tranches_horaires_alternatives") or ""
        liste_alt: list[str] = []
        if alternatives.strip():
            for morceau in alternatives.replace("\n", ",").replace(";", ",").split(","):
                if not morceau.strip():
                    continue
                norm = self._normaliser_tranche("tranches_horaires_alternatives", morceau)
                if norm is None:
                    liste_alt = []
                    break
                if norm not in liste_alt:
                    liste_alt.append(norm)
        data["tranches_horaires_alternatives_list"] = liste_alt

        # ── Contrainte physique de la boucle : visuels x durée <= fréquence ──
        duree = int(data["duree_passage"]) if data.get("duree_passage") else None
        visuels = int(data.get("nombre_visuels") or 1)
        jours_ajout = int(data.get("jours_ajout") or 0)
        if duree:
            for freq in (data.get("frequence"), data.get("frequence_jours_ajout") if jours_ajout else None):
                if freq:
                    boucle = eng.analyser_boucle(int(freq), duree, visuels)
                    if not boucle["compatible"]:
                        self.add_error("nombre_visuels", boucle["message"])
                        break
        return data


# ─────────────────────────────────────────────────────────────────────────────
#  OUTILS D'ASSEMBLAGE (sans logique de calcul : tout vient du moteur)
# ─────────────────────────────────────────────────────────────────────────────

def _supports_ecran_operationnels(support_ids=None) -> list[Support]:
    supports = Support.objects.filter(
        type_support="ecran", actif=True, etat__in=Support.ETATS_OPERATIONNELS,
    ).order_by("code")
    if support_ids is not None:
        supports = supports.filter(pk__in=support_ids)
    return list(supports)


def _construire_details_ecrans(
    ecrans_qs, frequence: int, minutes: int, nb_jours: int, nb_ecrans_bloc: int,
    duree_passage: int, date_debut, nombre_visuels: int, bloc_label: str = "principal",
) -> list[dict]:
    """Détail + saturation par écran pour un bloc (principal ou ajout)."""
    if nb_jours <= 0 or nb_ecrans_bloc <= 0:
        return []

    spots_total = eng.spots(frequence, minutes / 60, nb_jours, nb_ecrans_bloc, nombre_visuels)
    par_jour_ecran = round(spots_total / nb_jours / nb_ecrans_bloc)
    # Impact quotidien d'UN écran, visuels inclus (l'ancien calcul les ignorait).
    impact_sec = eng.impact_secondes_jour_ecran(frequence, minutes, duree_passage, nombre_visuels)
    # N visuels de d secondes par intervalle = occupation d'un spot de N x d secondes.
    duree_boucle = duree_passage * max(nombre_visuels, 1)

    details = []
    for support in ecrans_qs.select_related("ecran_info"):
        ecran_info = getattr(support, "ecran_info", None)
        taux_actuel = taux_apres = peut = msg = None

        if ecran_info and date_debut:
            taux_actuel = ecran_info.taux_occupation_pourcentage(date_debut)
            sec_dispo = ecran_info.secondes_disponibles_jour(date_debut)
            occupe = ecran_info.calculer_occupation_reelle(date_debut)
            if sec_dispo:
                taux_apres = round(min(((occupe + impact_sec) / sec_dispo) * 100, 100), 2)
            peut, msg = ecran_info.peut_accueillir_spot(
                duree_sec=duree_boucle,
                frequence_min=frequence / 60,
                date_debut=date_debut,
                date_fin=date_debut + timedelta(days=nb_jours - 1),
            )

        details.append({
            "support": support,
            "taux_actuel": taux_actuel,
            "taux_apres": taux_apres,
            "peut_accueillir": peut,
            "message_dispo": msg,
            "spots_par_jour": par_jour_ecran,
            "spots_total": round(spots_total / nb_ecrans_bloc),
            "bloc": bloc_label,
        })
    return details


def _moyenne(valeurs) -> float | None:
    valeurs = [v for v in valeurs if v is not None]
    return round(sum(valeurs) / len(valeurs), 1) if valeurs else None


def construire_resultats_mode_a(
    *, frequence: int, tranches: str, nb_jours: int, ecrans_qs, nb_ecrans: int,
    duree_passage: int, date_debut, nombre_visuels: int,
    jours_ajout: int = 0, frequence_ajout: int = 0, tranches_ajout: str | None = None,
    ecrans_ajout_qs=None, nb_ecrans_ajout: int = 0,
) -> dict:
    """Calcul direct : 1 bloc principal + 1 bloc additionnel optionnel."""
    visuels = max(nombre_visuels, 1)
    plages = eng.parser_tranches(tranches)
    minutes = eng.duree_minutes(plages)

    bloc1 = Bloc(nb_jours, frequence, minutes, nb_ecrans, visuels, duree_passage)
    blocs = [bloc1]
    bloc2 = None
    minutes_ajout = 0
    if jours_ajout > 0 and frequence_ajout and tranches_ajout:
        minutes_ajout = eng.duree_minutes(eng.parser_tranches(tranches_ajout))
        if minutes_ajout > 0:
            bloc2 = Bloc(jours_ajout, frequence_ajout, minutes_ajout, nb_ecrans_ajout, visuels, duree_passage)
            blocs.append(bloc2)

    ev = eng.evaluer_blocs(blocs)
    spots_principal = round(bloc1.spots)
    spots_ajout = round(bloc2.spots) if bloc2 else 0
    total = spots_principal + spots_ajout          # somme des arrondis : pas d'écart d'affichage
    jours_total = nb_jours + (jours_ajout if bloc2 else 0)

    details = _construire_details_ecrans(
        ecrans_qs, frequence, minutes, nb_jours, nb_ecrans, duree_passage, date_debut, visuels, "principal",
    )
    nb_ecrans_total = nb_ecrans
    if bloc2:
        ids = set(ecrans_qs.values_list("pk", flat=True)) | set(ecrans_ajout_qs.values_list("pk", flat=True))
        nb_ecrans_total = len(ids) or nb_ecrans
        details += _construire_details_ecrans(
            ecrans_ajout_qs, frequence_ajout, minutes_ajout, jours_ajout, nb_ecrans_ajout,
            duree_passage, date_debut + timedelta(days=nb_jours), visuels, "ajout",
        )

    boucle = eng.analyser_boucle(frequence, duree_passage, visuels)
    resultats = {
        "mode": "direct",
        "frequence": frequence,
        "frequence_label": eng.label_frequence(frequence),
        "tranches_val": tranches,
        "heures_tranches": round(minutes / 60, 2),
        "minutes_tranches": minutes,
        "nb_jours": nb_jours,
        "nb_jours_total": jours_total,
        "nb_ecrans": nb_ecrans,
        "duree_passage": duree_passage,
        "nombre_visuels": visuels,
        "spots_par_heure": round((3600 / frequence) * visuels, 2),
        "spots_par_jour_ecran": round(bloc1.spots / nb_jours / nb_ecrans),
        "spots_par_jour_total": round(total / max(jours_total, 1)),
        "spots_total_ecran": round(total / max(nb_ecrans_total, 1)),
        "spots_total_tous": total,
        "spots_par_visuel": round(total / visuels),
        "heures_antenne": ev["heures_antenne"],
        "part_de_voix_pct": ev["part_de_voix_pct"],
        "presence_24h_pct": ev["presence_24h_pct"],
        "temps_pub_par_heure_sec": round(eng.impact_secondes_jour_ecran(frequence, 60, duree_passage, visuels), 1),
        "rotation_visuel_str": f"{frequence // 60} min" if frequence >= 60 else f"{frequence}s",
        "boucle": boucle,
        "timeline_hours": eng.construire_timeline(plages),
        "details_ecrans": details,
        "taux_moyen_actuel": _moyenne(d["taux_actuel"] for d in details if d["bloc"] == "principal"),
        "taux_moyen_apres": _moyenne(d["taux_apres"] for d in details if d["bloc"] == "principal"),
        "pct_realisation_cible": 100 if total else 0,
        "gain_spots": spots_ajout,
        "gain_pct": round(spots_ajout / spots_principal * 100, 1) if spots_ajout and spots_principal else 0,
    }
    if bloc2:
        resultats.update({
            "jours_ajout": jours_ajout,
            "frequence_ajout": frequence_ajout,
            "tranches_ajout": tranches_ajout,
            "ecrans_ajout": nb_ecrans_ajout,
            "spots_ajout": spots_ajout,
            "spots_principal": spots_principal,
            "nb_ecrans_principal": nb_ecrans,
            "nb_ecrans_ajout": nb_ecrans_ajout,
            "nb_ecrans_total": nb_ecrans_total,
        })
    return resultats


def construire_resultats_demande_ecran(configuration):
    if not isinstance(configuration, dict):
        raise ValidationError("La configuration de diffusion est invalide.")

    try:
        date_debut = datetime.strptime(configuration["date_debut"], "%Y-%m-%d").date()
        date_fin = datetime.strptime(configuration["date_fin"], "%Y-%m-%d").date()
        date_fin_principal = datetime.strptime(
            configuration.get("date_fin_principal") or configuration["date_fin"],
            "%Y-%m-%d",
        ).date()
        duree_passage = int(configuration["duree_passage"])
        frequence = int(configuration["frequence"])
        nombre_visuels = int(configuration.get("nombre_visuels", 1))
        jours_ajout = int(configuration.get("jours_ajout") or 0)
        frequence_ajout = int(configuration.get("frequence_ajout") or frequence)
        supports_principaux = [int(pk) for pk in configuration["supports"]]
        supports_ajout = [
            int(pk) for pk in configuration.get("supports_bloc2", [])
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValidationError("La configuration de diffusion est incomplète.") from exc

    if (
        date_fin < date_debut
        or date_fin_principal < date_debut
        or date_fin_principal > date_fin
        or duree_passage not in {int(value) for value, _ in DUREE_CHOICES}
        or frequence not in {int(value) for value, _ in FREQUENCE_CHOICES}
        or not 1 <= nombre_visuels <= 20
        or jours_ajout < 0
        or not supports_principaux
        or len(supports_principaux) != len(set(supports_principaux))
        or any(pk < 1 for pk in supports_principaux + supports_ajout)
    ):
        raise ValidationError("Les paramètres de diffusion sont incohérents.")

    jours_principaux = (date_fin_principal - date_debut).days + 1
    if date_fin != date_fin_principal + timedelta(days=jours_ajout):
        raise ValidationError("La période du bloc complémentaire est incohérente.")

    try:
        tranches = eng.formater_tranches(
            eng.parser_tranches(configuration["tranches_horaires"])
        )
        tranches_ajout = (
            eng.formater_tranches(
                eng.parser_tranches(configuration["tranches_ajout"])
            )
            if jours_ajout else ""
        )
    except (KeyError, TrancheError) as exc:
        raise ValidationError("Les tranches horaires de diffusion sont invalides.") from exc

    if not tranches or (jours_ajout and not tranches_ajout):
        raise ValidationError("Les tranches horaires de diffusion sont incomplètes.")
    if jours_ajout and (
        frequence_ajout not in {int(value) for value, _ in FREQUENCE_CHOICES}
        or not supports_ajout
        or len(supports_ajout) != len(set(supports_ajout))
    ):
        raise ValidationError("Le bloc complémentaire est incomplet.")

    ecrans = Support.objects.filter(pk__in=supports_principaux).order_by("code")
    ecrans_ajout = Support.objects.filter(pk__in=supports_ajout).order_by("code")
    if ecrans.count() != len(supports_principaux) or (
        jours_ajout and ecrans_ajout.count() != len(supports_ajout)
    ):
        raise ValidationError("Un écran associé à la demande n’existe plus.")

    return construire_resultats_mode_a(
        frequence=frequence,
        tranches=tranches,
        nb_jours=jours_principaux,
        ecrans_qs=ecrans,
        nb_ecrans=len(supports_principaux),
        duree_passage=duree_passage,
        date_debut=date_debut,
        nombre_visuels=nombre_visuels,
        jours_ajout=jours_ajout,
        frequence_ajout=frequence_ajout,
        tranches_ajout=tranches_ajout,
        ecrans_ajout_qs=ecrans_ajout,
        nb_ecrans_ajout=len(supports_ajout),
    )


def _appliquer_objectif_et_suggestions(
    resultats: dict, *, cible: int, par_ecran, total_saisi, frequence: int, minutes: int,
    nb_jours: int, nb_ecrans: int, nombre_visuels: int, duree_passage: int,
    tranches: str, date_debut_saisie,
) -> None:
    """Écart à l'objectif + toutes les suggestions que le template sait afficher."""
    total = int(resultats["spots_total_tous"])
    ecart = cible - total                       # > 0 : manque ; < 0 : dépassement
    resultats.update({
        "nb_spots_cible": cible,
        "nb_spots_cible_par_ecran": par_ecran,
        "nb_spots_cible_total_saisi": total_saisi,
        "ecart_objectif": ecart,
        "pct_realisation_cible": round(min(100.0, total / max(cible, 1) * 100), 1),
    })
    if ecart > 0:
        resultats["manque"] = ecart
    elif ecart < 0:
        resultats["depassement"] = -ecart
    else:
        resultats["manque"] = 0
        return

    visuels = max(nombre_visuels, 1)
    depart = eng.debut_tranche(tranches)
    spots_principal = int(resultats.get("spots_principal", total))
    spots_ajout = int(resultats.get("spots_ajout", 0))

    # Même période, mêmes écrans : changer fréquence + durée de tranche
    resultats["ajustements_meme_periode"] = eng.generer_ajustements_meme_periode(
        objectif=cible, nb_jours=nb_jours, nb_ecrans=nb_ecrans, nombre_visuels=visuels,
        duree_passage=duree_passage, frequence_actuelle=frequence, minutes_actuelles=minutes,
        depart=depart, frequences=FREQUENCES_DISPONIBLES,
    )

    if ecart > 0:
        # Le bloc 2 proposé REMPLACE l'éventuel bloc 2 actuel -> on vise le manque vs le bloc 1 seul.
        manque_principal = max(cible - spots_principal, 0)
        resultats["combinaisons_complement"] = eng.generer_combinaisons_complement(
            manque_principal, visuels, duree_passage, nb_ecrans_max=nb_ecrans,
            frequence_reference=frequence, depart=depart, frequences=FREQUENCES_DISPONIBLES,
        )
        return

    reduction = eng.calculer_reduction_jours(
        frequence, minutes, nb_ecrans, visuels, nb_jours, max(cible - spots_ajout, 0),
    )
    if not reduction:
        return
    if date_debut_saisie and reduction["nb_jours_reduit"] > 0:
        reduction["date_fin_reduite"] = (
            date_debut_saisie + timedelta(days=reduction["nb_jours_reduit"] - 1)
        ).isoformat()
    resultats["reduction_jours"] = reduction

    if not reduction["cas_particulier"] and reduction["manque_apres_reduction"] > 0:
        combos = eng.generer_combinaisons_complement(
            reduction["manque_apres_reduction"], visuels, duree_passage, nb_ecrans_max=nb_ecrans,
            frequence_reference=frequence, depart=depart, frequences=FREQUENCES_DISPONIBLES,
        )
        resultats["combinaisons_ajustement"] = [
            {**c,
             "total_final": reduction["spots_avec_jours_reduits"] + c["spots_obtenus"],
             "ecart_final": reduction["spots_avec_jours_reduits"] + c["spots_obtenus"] - cible}
            for c in combos
        ]


def _url_creation_campagne(
    *, duree_passage, frequence, nombre_visuels, tranches, ecrans_qs, date_debut, nb_jours,
    resultats: dict, ecrans_ajout_qs, mode_chiffre_affaires="estime",
    chiffre_affaires_cible=None, prix_unitaire_spot=None,
) -> str:
    """
    Dates toujours renseignées (l'ancien code n'en passait aucune quand l'utilisateur
    avait saisi seulement nb_jours) et période du bloc 2 incluse dans date_fin.
    """
    params = {
        "nom": "Campagne écran simulée",
        "type_support": "ecran",
        "duree_passage": duree_passage,
        "frequence": frequence,
        "nombre_visuels": nombre_visuels,
        "tranches_horaires": tranches,
        "supports": ",".join(str(pk) for pk in ecrans_qs.values_list("pk", flat=True)),
        "date_debut": date_debut.isoformat(),
    }
    if mode_chiffre_affaires == "cible" and chiffre_affaires_cible is not None:
        params["prix_global"] = str(chiffre_affaires_cible)
    elif prix_unitaire_spot is not None:
        params["prix"] = str(prix_unitaire_spot)
    fin_principal = date_debut + timedelta(days=nb_jours - 1)
    if resultats.get("jours_ajout"):
        params.update({
            "jours_ajout": resultats["jours_ajout"],
            "frequence_ajout": resultats["frequence_ajout"],
            "tranches_ajout": resultats["tranches_ajout"],
            "supports_bloc2": ",".join(str(pk) for pk in ecrans_ajout_qs.values_list("pk", flat=True)),
            "date_fin_principal": fin_principal.isoformat(),
            "date_fin": (fin_principal + timedelta(days=resultats["jours_ajout"])).isoformat(),
        })
    else:
        params["date_fin"] = fin_principal.isoformat()
    return f"{reverse('campagne_create')}?{urlencode(params)}"


def _valider_configuration_demande(config):
    if not isinstance(config, dict):
        raise ValueError("Configuration écran invalide.")

    def valeur(cle, defaut=""):
        valeurs = config.get(cle, [defaut])
        if not isinstance(valeurs, list) or len(valeurs) != 1:
            raise ValueError(f"Valeur invalide pour {cle}.")
        return valeurs[0]

    def entier(cle, defaut=None):
        brut = valeur(cle, "" if defaut is None else str(defaut))
        if not brut and defaut is None:
            raise ValueError(f"Valeur manquante pour {cle}.")
        try:
            return int(brut)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Valeur invalide pour {cle}.") from exc

    def montant_optionnel(cle):
        brut = valeur(cle)
        if not brut:
            return None
        try:
            montant = Decimal(str(brut))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(f"Montant invalide pour {cle}.") from exc
        if montant <= 0:
            raise ValueError(f"Montant invalide pour {cle}.")
        return montant

    def supports(cle, requis):
        brut = valeur(cle)
        try:
            ids = [int(pk) for pk in brut.split(",") if pk]
        except (AttributeError, ValueError) as exc:
            raise ValueError(f"Liste d’écrans invalide pour {cle}.") from exc
        if (requis and not ids) or len(ids) != len(set(ids)) or any(pk < 1 for pk in ids):
            raise ValueError(f"Liste d’écrans invalide pour {cle}.")
        return ids

    try:
        date_debut = datetime.strptime(valeur("date_debut"), "%Y-%m-%d").date()
        date_fin = datetime.strptime(valeur("date_fin"), "%Y-%m-%d").date()
        date_fin_principal = datetime.strptime(
            valeur("date_fin_principal", valeur("date_fin")),
            "%Y-%m-%d",
        ).date()
    except ValueError as exc:
        raise ValueError("Période de diffusion invalide.") from exc
    if date_fin < date_debut or date_fin_principal < date_debut or date_fin_principal > date_fin:
        raise ValueError("Période de diffusion invalide.")

    duree = entier("duree_passage")
    frequence = entier("frequence")
    visuels = entier("nombre_visuels", 1)
    if duree not in {int(value) for value, _ in DUREE_CHOICES}:
        raise ValueError("Durée de spot invalide.")
    if frequence not in {int(value) for value, _ in FREQUENCE_CHOICES}:
        raise ValueError("Fréquence de diffusion invalide.")
    if not 1 <= visuels <= 20:
        raise ValueError("Nombre de visuels invalide.")

    tranches = valeur("tranches_horaires")
    try:
        tranches = eng.formater_tranches(eng.parser_tranches(tranches))
    except TrancheError as exc:
        raise ValueError("Tranches horaires invalides.") from exc

    supports_principaux = supports("supports", requis=True)
    jours_ajout = entier("jours_ajout", 0)
    supports_ajout = supports("supports_bloc2", requis=False)
    frequence_ajout = entier("frequence_ajout", 0)
    nombre_spots = entier("nombre_spots", 0)
    chiffre_affaires_cible = montant_optionnel("chiffre_affaires_cible")
    prix_unitaire_spot = montant_optionnel("prix_unitaire_spot")
    prix_global = montant_optionnel("prix_global")
    mode_chiffre_affaires = valeur("mode_chiffre_affaires")
    if not mode_chiffre_affaires:
        mode_chiffre_affaires = "cible" if prix_global is not None else "estime"
    if mode_chiffre_affaires not in {"cible", "estime"}:
        raise ValueError("Mode de chiffre d’affaires invalide.")
    if mode_chiffre_affaires == "cible":
        chiffre_affaires_cible = chiffre_affaires_cible or prix_global
        if chiffre_affaires_cible is None:
            raise ValueError("Chiffre d’affaires cible manquant.")
        prix_global = chiffre_affaires_cible
    else:
        prix_global = None
    objectif_total_spots = entier("nb_spots_cible_total", 0)
    tranches_ajout = valeur("tranches_ajout")
    if nombre_spots < 0:
        raise ValueError("Nombre de spots invalide.")
    if (
        mode_chiffre_affaires != "cible"
        and chiffre_affaires_cible is not None
        and prix_unitaire_spot is not None
    ):
        objectif_calcule = int(
            (chiffre_affaires_cible / prix_unitaire_spot).to_integral_value(rounding=ROUND_FLOOR)
        )
        if objectif_total_spots != objectif_calcule:
            raise ValueError("L’objectif total ne correspond pas au chiffre d’affaires et au prix unitaire.")
    if jours_ajout:
        if frequence_ajout not in {int(value) for value, _ in FREQUENCE_CHOICES} or not supports_ajout:
            raise ValueError("Configuration du second bloc invalide.")
        try:
            tranches_ajout = eng.formater_tranches(eng.parser_tranches(tranches_ajout))
        except TrancheError as exc:
            raise ValueError("Tranches horaires du second bloc invalides.") from exc
        if date_fin != date_fin_principal + timedelta(days=jours_ajout):
            raise ValueError("La période du second bloc est incohérente.")
    else:
        date_fin_principal = date_fin
        supports_ajout = []
        frequence_ajout = 0
        tranches_ajout = ""

    support_ids = set(supports_principaux + supports_ajout)
    supports_valides = _supports_ecran_operationnels(support_ids)
    if len(supports_valides) != len(support_ids):
        raise ValueError("Un ou plusieurs écrans ne sont plus opérationnels.")
    configuration = {
        "date_debut": date_debut.isoformat(),
        "date_fin": date_fin.isoformat(),
        "date_fin_principal": date_fin_principal.isoformat(),
        "duree_passage": duree,
        "frequence": frequence,
        "nombre_visuels": visuels,
        "nombre_spots": nombre_spots,
        "mode_chiffre_affaires": mode_chiffre_affaires,
        "tranches_horaires": tranches,
        "supports": supports_principaux,
        "jours_ajout": jours_ajout,
        "frequence_ajout": frequence_ajout,
        "tranches_ajout": tranches_ajout,
        "supports_bloc2": supports_ajout,
    }
    if objectif_total_spots:
        configuration["objectif_total_spots"] = objectif_total_spots
    if prix_global is not None:
        configuration["prix_global"] = str(prix_global)
    if chiffre_affaires_cible is not None:
        configuration["chiffre_affaires_cible"] = str(chiffre_affaires_cible)
    if prix_unitaire_spot is not None:
        configuration.update({
            "prix_unitaire_spot": str(prix_unitaire_spot),
            "chiffre_affaires_estime": str(
                (prix_unitaire_spot * Decimal(nombre_spots)).quantize(Decimal("0.01"))
            ),
        })
    return configuration, date_debut, date_fin, supports_valides


def _verifier_campagne_ecran_modifiable(campagne):
    if campagne.statut not in (Campagne.STATUT_BROUILLON, Campagne.STATUT_A_VENIR):
        raise ValidationError(
            "La campagne écran est déjà lancée; sa demande ne peut plus être modifiée."
        )
    if campagne.preuves_diffusion.exists() or campagne.pige_fichiers.exists():
        raise ValidationError(
            "La campagne contient déjà des preuves de diffusion; sa demande ne peut plus être modifiée."
        )
    if any(
        ligne.logs.exists()
        or ligne.preuves_diffusion.exists()
        or ligne.pige_fichiers_drive.exists()
        for ligne in campagne.lignes.all()
    ):
        raise ValidationError(
            "La campagne contient déjà des éléments de suivi; sa demande ne peut plus être modifiée."
        )


def _synchroniser_campagne_ecran(
    campagne,
    ancienne_configuration,
    configuration,
    demande,
    client,
    contrat,
    prix_global,
    prix_unitaire_spot,
):
    if campagne.type_support != Support.TYPE_ECRAN:
        raise ValidationError("La demande écran est liée à une campagne qui n’est pas un écran.")
    _verifier_campagne_ecran_modifiable(campagne)

    try:
        ancienne_fin_principale = datetime.strptime(
            ancienne_configuration.get("date_fin_principal")
            or ancienne_configuration["date_fin"],
            "%Y-%m-%d",
        ).date()
        date_debut = datetime.strptime(configuration["date_debut"], "%Y-%m-%d").date()
        date_fin = datetime.strptime(configuration["date_fin"], "%Y-%m-%d").date()
        date_fin_principale = datetime.strptime(
            configuration["date_fin_principal"],
            "%Y-%m-%d",
        ).date()
    except (KeyError, TypeError, ValueError) as exc:
        raise ValidationError("La période de diffusion de la campagne est invalide.") from exc

    campagne.nom = demande.nom_campagne or campagne.nom
    campagne.date_debut = date_debut
    campagne.date_fin = date_fin
    campagne.duree_passage = configuration["duree_passage"]
    campagne.frequence = configuration["frequence"]
    campagne.nombre_visuels = configuration["nombre_visuels"]
    campagne.tranches_horaires = configuration["tranches_horaires"]
    campagne.annonceur = demande.societe or demande.nom_contact
    if client:
        campagne.client = client
    campagne.contrat = contrat
    if contrat:
        campagne.prix_global = None
        campagne.prix = Decimal("0.00")
    else:
        campagne.prix_global = prix_global
        campagne.prix = prix_unitaire_spot or Decimal("0.00")
    campagne.save(update_fields=[
        "nom", "date_debut", "date_fin", "duree_passage", "frequence",
        "nombre_visuels", "tranches_horaires", "annonceur", "client", "contrat",
        "prix", "prix_global", "updated_at",
    ])

    blocs = {
        1: {
            "supports": set(configuration["supports"]),
            "date_debut": date_debut,
            "date_fin": date_fin_principale,
            "frequence": configuration["frequence"],
            "tranches": configuration["tranches_horaires"],
        },
    }
    if configuration["jours_ajout"]:
        blocs[2] = {
            "supports": set(configuration["supports_bloc2"]),
            "date_debut": date_fin_principale + timedelta(days=1),
            "date_fin": date_fin,
            "frequence": configuration["frequence_ajout"],
            "tranches": configuration["tranches_ajout"],
        }

    lignes_restantes = {}
    for numero_bloc, bloc in blocs.items():
        for support_id in bloc["supports"]:
            lignes_restantes[(numero_bloc, support_id)] = {
            "date_debut": bloc["date_debut"],
            "date_fin": bloc["date_fin"],
            "duree_passage": configuration["duree_passage"],
            "frequence": bloc["frequence"],
            "tranches_horaires": bloc["tranches"],
            }
    for ligne in campagne.lignes.select_for_update().filter(
        support__type_support=Support.TYPE_ECRAN,
    ):
        ligne_debut = ligne.date_debut or campagne.date_debut
        numero_bloc = 2 if ligne_debut > ancienne_fin_principale else 1
        valeurs = lignes_restantes.pop((numero_bloc, ligne.support_id), None)
        if valeurs is None:
            ligne.delete()
            continue
        for champ, valeur in valeurs.items():
            setattr(ligne, champ, valeur)
        ligne.save(update_fields=list(valeurs))

    LigneCampagne.objects.bulk_create([
        LigneCampagne(
            campagne=campagne,
            support_id=support_id,
            **valeurs,
        )
        for (_, support_id), valeurs in lignes_restantes.items()
    ])
    campagne.auto_update_statut()


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW
# ─────────────────────────────────────────────────────────────────────────────

class SimulationCampagneEcranView(FormView):
    template_name = "campaigns/simulation_ecran.html"
    form_class = SimulationCampagneEcranForm

    def get_form(self, form_class=None):
        if form_class is None:
            form_class = self.get_form_class()
        return form_class(self.request.GET) if self.request.GET else form_class()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        demande_modification = getattr(self, "demande_ecran_modification", None)
        initial_contact = {}
        if demande_modification:
            client = demande_modification.client
            if not client:
                client = Client.objects.filter(
                    email__iexact=demande_modification.email,
                    actif=True,
                ).order_by("pk").first()
            initial_contact = {
                "client": client.pk if client else "",
                "nom_campagne": demande_modification.nom_campagne,
                "message": demande_modification.message,
                "contrat": (
                    demande_modification.campagne.contrat_id
                    if demande_modification.campagne_id
                    else (demande_modification.configuration_ecran or {}).get("contrat_id", "")
                ),
            }
        context.update({"title": "Simulation de campagne écran", "resultats": None,
                        "propositions": None, "erreur": None,
                        "demande_ecran_modification": demande_modification,
                        "formulaire_demande": DemandeEcranContactForm(
                            user=self.request.user,
                            demande=demande_modification,
                            initial=initial_contact,
                        ),
                        "simulation_url": self.request.get_full_path()})

        form = context["form"]
        if not self.request.GET or not form.is_valid():
            return context

        data = form.cleaned_data
        duree_passage = int(data["duree_passage"])
        nb_jours = data["nb_jours"]
        date_debut_saisie = data.get("date_debut")
        date_fin_saisie = data.get("date_fin")
        date_debut = date_debut_saisie or timezone.localdate()
        jours_ajout = int(data.get("jours_ajout") or 0)
        # Période totale (bloc 1 + bloc 2) : sert à contrôler la disponibilité des écrans
        date_fin_principal = date_fin_saisie or (date_debut + timedelta(days=nb_jours - 1) if nb_jours else None)


        frequence = int(data["frequence"]) if data.get("frequence") else None
        tranches = data.get("tranches_horaires") or None
        nb_spots_cible_par_ecran = data.get("nb_spots_cible")
        nb_spots_cible_total = data.get("nb_spots_cible_total")
        scenario_applique = self.request.GET.get("scenario_applique") == "1"
        a_objectif = nb_spots_cible_par_ecran is not None or nb_spots_cible_total is not None
        objectif_et_periode_fixes = bool(nb_jours and a_objectif) and not scenario_applique
        nombre_visuels = int(data.get("nombre_visuels") or 1)
        tranches_alternatives = data.get("tranches_horaires_alternatives_list") or []

        ecrans_selectionnes = list(data.get("ecrans") or [])
        nb_ecrans_cible = data.get("nb_ecrans_cible")
        ecrans_fixes = bool(ecrans_selectionnes or nb_ecrans_cible)
        ecrans_operationnels = _supports_ecran_operationnels()

        if ecrans_selectionnes:
            nb_ecrans = len(ecrans_selectionnes)
            ecrans_qs = Support.objects.filter(pk__in=[s.pk for s in ecrans_selectionnes]).order_by("code")
            nb_ecrans_candidates = [nb_ecrans]
        elif nb_ecrans_cible:
            nb_ecrans = nb_ecrans_cible
            nb_ecrans_candidates = [nb_ecrans]
            ecrans_qs = Support.objects.filter(
                pk__in=[s.pk for s in ecrans_operationnels[:nb_ecrans]]
            ).order_by("code")
        else:
            nb_ecrans = 0
            nb_ecrans_candidates = list(range(1, len(ecrans_operationnels) + 1))
            ecrans_qs = Support.objects.none()

        nb_spots_cible = eng.normaliser_objectif_spots(
            nb_ecrans=nb_ecrans,
            objectif_par_ecran=nb_spots_cible_par_ecran,
            objectif_total=nb_spots_cible_total,
        ) if ecrans_fixes else nb_spots_cible_total

        target_query = urlencode(
            {"nb_spots_cible": nb_spots_cible_par_ecran} if nb_spots_cible_par_ecran is not None
            else {"nb_spots_cible_total": nb_spots_cible_total} if nb_spots_cible_total is not None
            else {}
        )
        screen_query = urlencode([("ecrans", pk) for pk in ecrans_qs.values_list("pk", flat=True)])
        frequence_ajout = int(data.get("frequence_jours_ajout") or data.get("frequence") or 0)
        tranches_ajout = data.get("tranches_horaires_jours_ajout") or tranches
        ecrans_ajout_qs = data.get("ecrans_jours_ajout") or ecrans_qs
        nb_ecrans_ajout = ecrans_ajout_qs.count() if hasattr(ecrans_ajout_qs, "count") else 1

        if not ecrans_operationnels and not ecrans_selectionnes:
            context["erreur"] = "Aucun écran opérationnel ne peut être utilisé pour cette recherche."
            return context
        if nb_ecrans_cible and nb_ecrans_cible > len(ecrans_operationnels) and not ecrans_selectionnes:
            context["erreur"] = f"Le parc compte seulement {len(ecrans_operationnels)} écran(s) opérationnel(s)."
            return context

        # ── Mode A : calcul direct ────────────────────────────────────────────
        if nb_jours and ecrans_fixes and frequence and tranches and not objectif_et_periode_fixes:
            resultats = construire_resultats_mode_a(
                frequence=frequence, tranches=tranches, nb_jours=nb_jours, ecrans_qs=ecrans_qs,
                nb_ecrans=nb_ecrans, duree_passage=duree_passage, date_debut=date_debut,
                nombre_visuels=nombre_visuels, jours_ajout=jours_ajout,
                frequence_ajout=frequence_ajout, tranches_ajout=tranches_ajout,
                ecrans_ajout_qs=ecrans_ajout_qs, nb_ecrans_ajout=nb_ecrans_ajout,
            )
            if nb_spots_cible is not None:
                _appliquer_objectif_et_suggestions(
                    resultats, cible=int(nb_spots_cible), par_ecran=nb_spots_cible_par_ecran,
                    total_saisi=nb_spots_cible_total, frequence=frequence,
                    minutes=resultats["minutes_tranches"], nb_jours=nb_jours, nb_ecrans=nb_ecrans,
                    nombre_visuels=nombre_visuels, duree_passage=duree_passage, tranches=tranches,
                    date_debut_saisie=date_debut_saisie,
                )
            if data.get("prix_unitaire_spot") is not None:
                resultats["chiffre_affaires_estime"] = str(
                    (
                        data["prix_unitaire_spot"]
                        * Decimal(resultats["spots_total_tous"])
                    ).quantize(Decimal("0.01"))
                )
            resultats["url_creer_campagne"] = _url_creation_campagne(
                duree_passage=duree_passage, frequence=frequence, nombre_visuels=nombre_visuels,
                tranches=tranches, ecrans_qs=ecrans_qs, date_debut=date_debut, nb_jours=nb_jours,
                resultats=resultats, ecrans_ajout_qs=ecrans_ajout_qs,
                mode_chiffre_affaires=data["mode_chiffre_affaires"],
                chiffre_affaires_cible=data.get("chiffre_affaires_cible"),
                prix_unitaire_spot=data.get("prix_unitaire_spot"),
            )
            parametres_creation = parse_qs(
                urlsplit(resultats["url_creer_campagne"]).query
            )
            resultats["date_debut"] = parametres_creation["date_debut"][0]
            resultats["date_fin"] = parametres_creation["date_fin"][0]
            configuration_demande = dict(
                parse_qs(urlsplit(resultats["url_creer_campagne"]).query)
            )
            configuration_demande["nombre_spots"] = [
                str(resultats["spots_total_tous"])
            ]
            configuration_demande["mode_chiffre_affaires"] = [
                data["mode_chiffre_affaires"]
            ]
            if data.get("nb_spots_cible_total") is not None:
                configuration_demande["nb_spots_cible_total"] = [
                    str(data["nb_spots_cible_total"])
                ]
            for cle in ("chiffre_affaires_cible", "prix_unitaire_spot"):
                montant = data.get(cle)
                if montant is not None:
                    configuration_demande[cle] = [str(montant)]
            resultats["configuration_demande"] = signing.dumps(
                configuration_demande,
                salt="campaigns.demande_ecran_simulation",
            )
            resultats["mode_chiffre_affaires"] = data["mode_chiffre_affaires"]
            context["resultats"] = resultats

        elif nb_jours or a_objectif:
            propositions = eng.generer_scenarios(
                duree_passage=duree_passage,
                nombre_visuels=nombre_visuels,
                nb_jours=nb_jours,
                nb_ecrans_candidates=nb_ecrans_candidates,
                objectif_total=nb_spots_cible_total,
                objectif_par_ecran=nb_spots_cible_par_ecran,
                frequences=FREQUENCES_DISPONIBLES,
                frequence_fixe=None if objectif_et_periode_fixes else frequence,
                tranches_fixes=None if objectif_et_periode_fixes else tranches,
                frequence_preferee=frequence if objectif_et_periode_fixes else None,
                tranche_reference=tranches if objectif_et_periode_fixes else None,
                tranches_alternatives=tranches_alternatives,
                max_resultats=50,
            )

            scenarios_valides = []
            tarification_query = urlencode({
                cle: data[cle]
                for cle in (
                    "chiffre_affaires_cible",
                    "prix_unitaire_spot",
                    "mode_chiffre_affaires",
                )
                if data.get(cle) is not None
            })
            for p in propositions:
                if date_debut_saisie:
                    debut_s = date_debut_saisie
                    fin_s = debut_s + timedelta(days=p["nb_jours"] - 1)
                elif date_fin_saisie:
                    fin_s = date_fin_saisie
                    debut_s = fin_s - timedelta(days=p["nb_jours"] - 1)
                else:
                    debut_s = date_debut
                    fin_s = debut_s + timedelta(days=p["nb_jours"] - 1)

                if ecrans_selectionnes:
                    supports_s = ecrans_selectionnes
                else:
                    supports_s = ecrans_operationnels
                if len(supports_s) < p["nb_ecrans"]:
                    continue

                retenus = supports_s[:p["nb_ecrans"]]
                support_query = urlencode([("ecrans", s.pk) for s in retenus])
                p["support_query"] = support_query
                p["supports_label"] = ", ".join(s.code for s in retenus)
                p["date_debut"] = debut_s.isoformat()
                p["date_fin"] = fin_s.isoformat()
                p["query"] = urlencode({
                    "duree_passage": duree_passage,
                    "frequence": p["frequence"],
                    "tranches_horaires": p["tranches_val"],
                    "nb_jours": p["nb_jours"],
                    "date_debut": p["date_debut"],
                    "nombre_visuels": nombre_visuels,
                })
                if target_query:
                    p["query"] += f"&{target_query}"
                if tarification_query:
                    p["query"] += f"&{tarification_query}"
                if support_query:
                    p["query"] += f"&{support_query}"
                p["query"] += "&scenario_applique=1"
                scenarios_valides.append(p)

            if not scenarios_valides:
                context["erreur"] = (
                    "Aucune combinaison compatible avec les paramètres et le parc d’écrans opérationnels n’a été trouvée. "
                    "La cible peut être impossible à atteindre avec les fréquences et tranches horaires autorisées "
                    "(vérifiez aussi que visuels x durée du spot tient dans la fréquence)."
                )
            elif a_objectif:
                configuration_actuelle = None
                if objectif_et_periode_fixes and ecrans_fixes and frequence and tranches:
                    minutes_act = eng.duree_minutes(eng.parser_tranches(tranches))
                    total_actuel = round(eng.spots(frequence, minutes_act / 60, nb_jours, nb_ecrans, nombre_visuels))
                    deja = any(
                        p["frequence"] == frequence and p["tranches_val"] == tranches
                        and p["nb_jours"] == nb_jours and p["nb_ecrans"] == nb_ecrans
                        for p in scenarios_valides
                    )
                    if not deja:
                        query_actuelle = urlencode({
                            "duree_passage": duree_passage, "frequence": frequence,
                            "tranches_horaires": tranches, "nb_jours": nb_jours,
                            "date_debut": date_debut.isoformat(), "nombre_visuels": nombre_visuels,
                            "scenario_applique": "1",
                        })
                        if target_query:
                            query_actuelle += f"&{target_query}"
                        if tarification_query:
                            query_actuelle += f"&{tarification_query}"
                        if screen_query:
                            query_actuelle += f"&{screen_query}"
                        configuration_actuelle = {
                            "frequence_label": eng.label_frequence(frequence),
                            "tranches": tranches,
                            "nb_jours": nb_jours,
                            "nb_ecrans": nb_ecrans,
                            "spots_total": total_actuel,
                            "ecart_pct": round((total_actuel - nb_spots_cible) / nb_spots_cible * 100, 2),
                            "supports_label": ", ".join(ecrans_qs.values_list("code", flat=True)),
                            "query": query_actuelle,
                        }
                context.update({
                    "propositions": scenarios_valides,
                    "configuration_actuelle": configuration_actuelle,
                    "nb_spots_cible": nb_spots_cible,
                    "nb_spots_cible_par_ecran": nb_spots_cible_par_ecran,
                    "nb_spots_cible_total_saisi": nb_spots_cible_total,
                    "nb_jours": nb_jours,
                    "nb_ecrans": nb_ecrans,
                    "duree_passage": duree_passage,
                    "target_query": target_query,
                })
            else:
                context["exploration_scenarios"] = scenarios_valides
                context["nb_jours"] = nb_jours
        else:
            context["erreur"] = "Renseignez une période ou un objectif de spots pour définir la recherche."

        return context

    def get(self, request, *args, **kwargs):
        self.demande_ecran_modification = None
        edit_uuid = request.GET.get("modifier_demande")
        if edit_uuid:
            if not request.user.is_authenticated or not getattr(
                request.user, "is_staff_regie_role", False
            ):
                raise Http404
            try:
                demande = get_object_or_404(
                    DemandeReservation.objects.select_related("client", "campagne__contrat"),
                    uuid=edit_uuid,
                )
            except (TypeError, ValueError, ValidationError) as exc:
                raise Http404 from exc
            if (
                not demande.configuration_ecran
                or demande.statut == DemandeReservation.STATUT_BROUILLON
                or not demande.peut_modifier_emplacements
            ):
                messages.error(request, "Cette demande écran ne peut plus être modifiée.")
                return redirect("demande_detail", uuid=demande.uuid)
            campagne = demande.campagne if demande.campagne_id else None
            if campagne and campagne.statut != Campagne.STATUT_ANNULEE:
                try:
                    _verifier_campagne_ecran_modifiable(campagne)
                except ValidationError as exc:
                    messages.error(request, " ".join(exc.messages))
                    return redirect("demande_detail", uuid=demande.uuid)
            self.demande_ecran_modification = demande
        return render(request, self.template_name, self.get_context_data())


class DemandeEcranDepuisSimulationView(View):
    def post(self, request, *args, **kwargs):
        edit_uuid = request.POST.get("modifier_demande")
        demande_modification = None
        if edit_uuid:
            if not request.user.is_authenticated or not getattr(
                request.user, "is_staff_regie_role", False
            ):
                raise Http404
            try:
                demande_modification = get_object_or_404(
                    DemandeReservation.objects.select_related("client", "campagne__contrat"),
                    uuid=edit_uuid,
                )
            except (TypeError, ValueError, ValidationError) as exc:
                raise Http404 from exc
            if (
                not demande_modification.configuration_ecran
                or demande_modification.statut == DemandeReservation.STATUT_BROUILLON
                or not demande_modification.peut_modifier_emplacements
            ):
                messages.error(request, "Cette demande écran ne peut plus être modifiée.")
                return redirect("demande_detail", uuid=demande_modification.uuid)
            campagne = (
                demande_modification.campagne
                if demande_modification.campagne_id else None
            )
            if campagne and campagne.statut != Campagne.STATUT_ANNULEE:
                try:
                    _verifier_campagne_ecran_modifiable(campagne)
                except ValidationError as exc:
                    messages.error(request, " ".join(exc.messages))
                    return redirect("demande_detail", uuid=demande_modification.uuid)

        form = DemandeEcranContactForm(
            request.POST,
            user=request.user,
            demande=demande_modification,
        )
        retour = request.POST.get("retour", "")
        if not url_has_allowed_host_and_scheme(
            retour,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            retour = reverse("simulation_ecran")

        if not form.is_valid():
            messages.error(request, "Vérifiez les champs avant d’enregistrer la demande.")
            return redirect(retour)

        try:
            config = signing.loads(
                request.POST.get("configuration", ""),
                salt="campaigns.demande_ecran_simulation",
                max_age=86400,
            )
            mode_chiffre_affaires = request.POST.get("mode_chiffre_affaires")
            if mode_chiffre_affaires is not None:
                if mode_chiffre_affaires not in {"cible", "estime"}:
                    raise ValueError("Mode de chiffre d’affaires invalide.")
                config["mode_chiffre_affaires"] = [mode_chiffre_affaires]
                chiffre_affaires_cible = request.POST.get("chiffre_affaires_cible")
                if mode_chiffre_affaires == "cible" and chiffre_affaires_cible:
                    try:
                        montant_cible = SimulationCampagneEcranForm.base_fields[
                            "chiffre_affaires_cible"
                        ].clean(chiffre_affaires_cible)
                    except ValidationError as exc:
                        raise ValueError("Chiffre d’affaires cible invalide.") from exc
                    config["chiffre_affaires_cible"] = [str(montant_cible)]
            configuration, date_debut, date_fin, supports = _valider_configuration_demande(config)
        except signing.SignatureExpired:
            logger.info("Configuration de demande écran expirée.")
            messages.error(request, "La simulation a expiré. Relancez-la avant d’envoyer la demande.")
            return redirect(retour)
        except signing.BadSignature:
            logger.warning("Signature invalide pour une demande de campagne écran.")
            messages.error(request, "La configuration de la simulation est invalide. Relancez-la avant d’envoyer la demande.")
            return redirect(retour)
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            logger.info("Configuration de demande écran rejetée : %s", exc)
            messages.error(request, f"La configuration de la simulation n’est plus valide ({exc}). Relancez-la.")
            return redirect(retour)

        contact = form.cleaned_data
        contrat = contact.get("contrat")
        if contrat:
            if date_debut < contrat.date_debut or date_fin > contrat.date_fin:
                messages.error(
                    request,
                    "Les dates de diffusion doivent être comprises dans la période du contrat.",
                )
                return redirect(retour)
            configuration["contrat_id"] = contrat.pk
            for cle in (
                "prix_global",
                "chiffre_affaires_cible",
                "prix_unitaire_spot",
                "chiffre_affaires_estime",
            ):
                configuration.pop(cle, None)
            configuration["mode_chiffre_affaires"] = "estime"
        else:
            configuration.pop("contrat_id", None)
        mode_chiffre_affaires = configuration.get("mode_chiffre_affaires", "estime")
        prix_global = (
            Decimal(configuration["chiffre_affaires_cible"])
            if not contrat and mode_chiffre_affaires == "cible"
            else None
        )
        prix_unitaire_spot = (
            Decimal(configuration["prix_unitaire_spot"])
            if not contrat
            and mode_chiffre_affaires == "estime"
            and configuration.get("prix_unitaire_spot") is not None
            else None
        )
        if demande_modification:
            try:
                with transaction.atomic():
                    demande = DemandeReservation.objects.select_for_update().select_related(
                        "campagne__contrat"
                    ).get(pk=demande_modification.pk)
                    ancienne_configuration = demande.configuration_ecran
                    if not contrat and not any(
                        configuration.get(cle) is not None
                        for cle in (
                            "prix_global",
                            "chiffre_affaires_cible",
                            "prix_unitaire_spot",
                        )
                    ) and ancienne_configuration.get("prix_global") is not None:
                        configuration["prix_global"] = ancienne_configuration["prix_global"]
                        prix_global = Decimal(ancienne_configuration["prix_global"])
                        configuration["chiffre_affaires_cible"] = str(prix_global)
                        configuration["mode_chiffre_affaires"] = "cible"
                        mode_chiffre_affaires = "cible"
                        prix_unitaire_spot = None
                    if (
                        demande.statut == DemandeReservation.STATUT_BROUILLON
                        or not demande.peut_modifier_emplacements
                    ):
                        raise ValidationError("Cette demande écran ne peut plus être modifiée.")

                    campagne = (
                        Campagne.objects.select_for_update().get(pk=demande.campagne_id)
                        if demande.campagne_id else None
                    )
                    if campagne and campagne.statut != Campagne.STATUT_ANNULEE:
                        _verifier_campagne_ecran_modifiable(campagne)

                    client = contact.get("client") or demande.client
                    demande.client = client
                    demande.nom_contact = (
                        (client.contact_nom or client.nom)
                        if client else contact.get("nom_contact", demande.nom_contact)
                    )
                    demande.societe = (
                        client.nom if client else contact.get("societe", demande.societe)
                    )
                    demande.email = (
                        client.email if client else contact.get("email", demande.email)
                    )
                    demande.telephone = (
                        client.telephone if client else contact.get("telephone", demande.telephone)
                    )
                    demande.date_debut_souhaitee = date_debut
                    demande.date_fin_souhaitee = date_fin
                    demande.nom_campagne = (
                        contact.get("nom_campagne")
                        or demande.nom_campagne
                        or "Campagne écran simulée"
                    )
                    demande.message = contact.get("message", "")
                    demande.configuration_ecran = configuration
                    demande.save(update_fields=[
                        "client", "nom_contact", "societe", "email", "telephone",
                        "date_debut_souhaitee", "date_fin_souhaitee", "nom_campagne",
                        "message", "configuration_ecran", "updated_at",
                    ])
                    demande.supports_souhaites.set(supports)

                    if campagne and campagne.statut != Campagne.STATUT_ANNULEE:
                        _synchroniser_campagne_ecran(
                            campagne,
                            ancienne_configuration,
                            configuration,
                            demande,
                            client,
                            contrat,
                            prix_global,
                            prix_unitaire_spot,
                        )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("demande_detail", uuid=demande_modification.uuid)

            messages.success(request, f"La demande écran {demande_modification.reference} a été mise à jour.")
            return redirect("demande_detail", uuid=demande_modification.uuid)

        client = contact.get("client")
        demande = DemandeReservation.objects.create(
            client=client,
            nom_contact=client.contact_nom or client.nom if client else contact["nom_contact"],
            societe=client.nom if client else contact.get("societe", ""),
            email=client.email if client else contact["email"],
            telephone=client.telephone if client else contact["telephone"],
            accepte_contact=True,
            date_debut_souhaitee=date_debut,
            date_fin_souhaitee=date_fin,
            nom_campagne=contact.get("nom_campagne", "") or "Campagne écran simulée",
            message=contact.get("message", ""),
            statut=DemandeReservation.STATUT_NOUVELLE,
            configuration_ecran=configuration,
        )
        demande.supports_souhaites.set(supports)

        from portail.views import ReserverEtape3View

        ReserverEtape3View()._send_emails(
            demande,
            [],
            supports,
            {"nom_campagne": demande.nom_campagne, "message": demande.message},
        )
        messages.success(request, f"Votre demande écran {demande.reference} a bien été envoyée.")
        if request.user.is_authenticated and getattr(request.user, "is_staff_regie_role", False):
            return redirect("demande_detail", uuid=demande.uuid)
        return redirect("portail:confirmation", uuid=demande.uuid)


class DemandeEcranContactForm(forms.Form):
    client = forms.ModelChoiceField(
        queryset=Client.objects.none(),
        label="Client existant",
        empty_label="— Sélectionner un client —",
        widget=forms.Select(attrs={
            "class": "form-select",
            "data-search-placeholder": "Rechercher un client...",
        }),
    )
    contrat = forms.ModelChoiceField(
        queryset=Contrat.objects.none(),
        label="Contrat associé (facultatif)",
        required=False,
        empty_label="— Aucun contrat —",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    nom_contact = forms.CharField(
        label="Nom complet",
        max_length=200,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "name"}),
    )
    societe = forms.CharField(
        label="Société",
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "organization"}),
    )
    email = forms.EmailField(
        label="Adresse e-mail",
        widget=forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
    )
    telephone = forms.CharField(
        label="Téléphone",
        max_length=30,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "tel"}),
    )
    nom_campagne = forms.CharField(
        label="Nom du projet",
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    message = forms.CharField(
        label="Message",
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )

    def __init__(self, *args, user=None, demande=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.demande = demande
        self.selection_client = bool(
            user and user.is_authenticated and getattr(user, "is_staff_regie_role", False)
        )
        if self.selection_client:
            queryset = Client.objects.filter(actif=True)
            if demande and demande.client_id:
                queryset = Client.objects.filter(Q(actif=True) | Q(pk=demande.client_id))
            self.fields["client"].queryset = queryset.order_by("nom")
            if demande:
                self.fields["client"].required = False
            for name in ("nom_contact", "societe", "email", "telephone"):
                self.fields.pop(name)
            client_id = (
                (self.data.get("client") if self.is_bound else self.initial.get("client"))
                or (demande.client_id if demande else None)
            )
            contrat_existant_id = None
            if demande:
                contrat_existant_id = (
                    demande.campagne.contrat_id
                    if demande.campagne_id
                    else (demande.configuration_ecran or {}).get("contrat_id")
                )
            if client_id:
                contrats = Contrat.objects.filter(client_id=client_id, actif=True)
                if contrat_existant_id:
                    contrats = Contrat.objects.filter(client_id=client_id).filter(
                        Q(actif=True) | Q(pk=contrat_existant_id)
                    )
                self.fields["contrat"].queryset = contrats.order_by("-date_debut", "pk")
                self.fields["contrat"].label_from_instance = lambda contrat: (
                    f"{contrat.reference} — {contrat.nom or contrat.get_type_document_display()} "
                    f"({contrat.date_debut:%d/%m/%Y} – {contrat.date_fin:%d/%m/%Y})"
                )
        else:
            self.fields.pop("client")
            self.fields.pop("contrat")
