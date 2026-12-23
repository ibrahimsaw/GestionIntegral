# portail/forms.py
import json
from django import forms
from django.utils import timezone
from campaigns.models import Client, DemandeReservation
from inventory.models import FacePanneau, Support


import json
from datetime import date

from django import forms
from django.utils import timezone

from inventory.models import FacePanneau, Support


class Etape1Form(forms.Form):
    """
    Étape 1 — Sélection des emplacements sur la carte + période souhaitée.

    Les champs `faces_selectionnees` et `supports_selectionnees` sont des
    champs cachés alimentés en JS (JSON.stringify d'une liste d'IDs) à chaque
    clic sur un marqueur de la carte. Adapte les `name=` des inputs côté
    template si tes noms diffèrent.
    """

    def __init__(self, *args, **kwargs):
        self.is_edit_mode = kwargs.pop('is_edit_mode', False)
        self.allow_past_dates = kwargs.pop('allow_past_dates', self.is_edit_mode)
        self.exclude_demande_id = kwargs.pop('exclude_demande_id', None)
        self.exclude_reservation_ids = kwargs.pop('exclude_reservation_ids', ())
        self.exclude_campagne_ids = kwargs.pop('exclude_campagne_ids', ())
        self.locations_only = kwargs.pop('locations_only', False)
        self.show_occupant = kwargs.pop('show_occupant', False)
        self.has_external_panel = kwargs.pop('has_external_panel', False)
        super().__init__(*args, **kwargs)

    faces_selectionnees = forms.CharField(
        widget=forms.HiddenInput(),
        required=False,
    )
    supports_selectionnees = forms.CharField(
        widget=forms.HiddenInput(),
        required=False,
    )
    date_debut = forms.DateField(
        label="Date de début souhaitée",
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )
    date_fin = forms.DateField(
        label="Date de fin souhaitée",
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )

    # ── Parsing des sélections JSON ────────────────────────────────────────
    def _parse_ids(self, raw, field_name):
        if not raw:
            return []
        try:
            ids = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            raise forms.ValidationError("Sélection invalide.")
        if not isinstance(ids, list):
            raise forms.ValidationError("Sélection invalide.")
        return ids

    def clean_faces_selectionnees(self):
        return self._parse_ids(self.cleaned_data.get('faces_selectionnees'), 'faces_selectionnees')

    def clean_supports_selectionnees(self):
        return self._parse_ids(self.cleaned_data.get('supports_selectionnees'), 'supports_selectionnees')

    def clean(self):
        cleaned = super().clean()
        faces_ids    = cleaned.get('faces_selectionnees') or []
        supports_ids = cleaned.get('supports_selectionnees') or []

        if not faces_ids and not supports_ids and not self.has_external_panel:
            raise forms.ValidationError(
                "Veuillez sélectionner au moins un emplacement sur la carte."
            )

        date_debut = cleaned.get('date_debut')
        date_fin   = cleaned.get('date_fin')

        if date_debut and date_fin:
            if date_fin <= date_debut:
                self.add_error('date_fin', "La date de fin doit être postérieure à la date de début.")
            if not self.allow_past_dates and date_debut < timezone.localdate():
                self.add_error('date_debut', "La date de début ne peut pas être dans le passé.")

        # ── Vérification d'existence ───────────────────────────────────────
        faces = list(
            FacePanneau.objects.filter(
                pk__in=faces_ids,
                support__actif=True,
            ).select_related('support')
        )
        if len(faces) != len(set(faces_ids)):
            raise forms.ValidationError("Une ou plusieurs faces sélectionnées sont introuvables.")

        supports = list(Support.objects.filter(pk__in=supports_ids, actif=True))
        if len(supports) != len(set(supports_ids)):
            raise forms.ValidationError("Un ou plusieurs écrans sélectionnés sont introuvables.")

        # ── Vérification de disponibilité réelle sur la période ───────────
        if date_debut and date_fin and not self.errors:
            indisponibles = []
            for face in faces:
                if face.is_disponibles(
                    date_debut,
                    date_fin,
                    self.exclude_demande_id,
                    exclude_reservation_ids=self.exclude_reservation_ids,
                    exclude_campagne_ids=self.exclude_campagne_ids,
                ):
                    continue
                detail = f"{face.support.code} Face {face.label}"
                if self.show_occupant:
                    demandes_occupantes = DemandeReservation.blocages_sur_periode(
                        date_debut, date_fin,
                    ).filter(faces_souhaitees=face)
                    if self.exclude_demande_id:
                        demandes_occupantes = demandes_occupantes.exclude(
                            pk=self.exclude_demande_id,
                        )
                    demande = demandes_occupantes.order_by(
                        'date_debut_souhaitee', 'pk',
                    ).first()
                    if demande:
                        detail += (
                            f" — Demande {demande.reference} · "
                            f"{demande.societe or 'Blocage temporaire'} · "
                            f"du {demande.date_debut_souhaitee:%d/%m/%Y} "
                            f"au {demande.date_fin_souhaitee:%d/%m/%Y}"
                        )
                indisponibles.append(detail)
            if indisponibles:
                if self.is_edit_mode:
                    message = (
                        "Les emplacements suivants ne sont plus disponibles pour cette modification "
                        "sur la période demandée : "
                    )
                else:
                    message = (
                        "Les emplacements suivants ne sont plus disponibles sur cette période : "
                    )
                raise forms.ValidationError(message + ", ".join(indisponibles))

        cleaned['faces_uuids']    = faces_ids
        cleaned['supports_uuids'] = supports_ids
        return cleaned


class Etape2Form(forms.Form):
    """Étape 2 — Détails complémentaires du projet (facultatif)."""

    nom_campagne = forms.CharField(
        label="Nom de la campagne / projet",
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Optionnel'}),
    )
    message = forms.CharField(
        label="Message / précisions",
        required=False,
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Optionnel'}),
    )


"""
Patch à fusionner dans portail/forms.py (ou l'app contenant Etape3Form).
⚠️ Je n'ai pas le fichier forms.py original — j'ai reconstitué les champs
existants d'après leur usage dans ReserverEtape3View (d['nom_contact'],
d.get('societe'), d['email'], d['telephone'], d.get('accepte_contact')).
Vérifie que les champs ci-dessous matchent bien tes vrais widgets/labels,
et ne garde que les ajouts (type_client, reference_client_saisie, clean())
si le reste diffère chez toi.
"""
from django import forms
from django.core.exceptions import ValidationError

from campaigns.models import Client, DemandeReservation

class Etape3Form(forms.Form):
    nom_contact = forms.CharField(
        max_length=200,
        required=False,
        label="Nom complet",
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    societe = forms.CharField(
        max_length=200,
        required=False,
        label="Nom de la société",
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    email = forms.EmailField(
        required=False,
        label="Email",
        widget=forms.EmailInput(attrs={'class': 'form-control'}),
    )
    telephone = forms.CharField(
        max_length=30,
        required=False,
        label="Téléphone",
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    # Consentement automatique : plus de case à cocher côté utilisateur,
    # la valeur est forcée à True dans clean() ci-dessous.
    accepte_contact = forms.BooleanField(
        required=False,
        widget=forms.HiddenInput(),
        label="Accepte d'être recontacté(e)",
    )

    type_client = forms.ChoiceField(
        choices=DemandeReservation.TYPE_CLIENT_CHOICES,
        initial=DemandeReservation.TYPE_CLIENT_NOUVEAU,
        widget=forms.RadioSelect,
        label="Vous êtes",
    )
    reference_client_saisie = forms.CharField(
        max_length=20,
        required=False,
        label="Votre référence client",
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'CLI-2026-A3F9K2',
        }),
    )

    def clean(self):
        cleaned_data = super().clean()
        type_client = cleaned_data.get('type_client')
        reference = cleaned_data.get('reference_client_saisie', '').strip()

        if type_client == DemandeReservation.TYPE_CLIENT_EXISTANT:
            if not reference:
                self.add_error(
                    'reference_client_saisie',
                    "Merci de renseigner votre référence client (ex: CLI-2026-A3F9K2)."
                )
            else:
                principal = Client.objects.filter(
                    reference__iexact=reference,
                    type_entite=Client.TYPE_CLIENT,
                ).first()
                if principal and not cleaned_data.get('societe'):
                    cleaned_data['societe'] = principal.nom
        else:
            for field, msg in [
                ('nom_contact', "Ce champ est obligatoire."),
                ('societe', "Ce champ est obligatoire."),
                ('email', "Ce champ est obligatoire."),
                ('telephone', "Ce champ est obligatoire."),
            ]:
                if not cleaned_data.get(field):
                    self.add_error(field, msg)

        # Le consentement n'est plus une option : toujours True,
        # indépendamment de ce que le frontend a envoyé (ou pas envoyé).
        cleaned_data['accepte_contact'] = True

        return cleaned_data


# ── Formulaire unique fusionnant les 3 étapes de réservation ─────────────────
# Les imports suivants sont déjà présents en haut du fichier ; on les répète
# ici pour s'assurer qu'ils sont disponibles quand la classe est définie.
from campaigns.models import DemandeReservation  # noqa: F811
from inventory.models import FacePanneau, Support  # noqa: F811


class ReserverUniquForm(forms.Form):
    """Formulaire unique fusionnant les 3 étapes de réservation."""

    # ── Étape 1 : sélection + période ─────────────────────────────────────
    faces_selectionnees = forms.CharField(widget=forms.HiddenInput(), required=False)
    supports_selectionnees = forms.CharField(widget=forms.HiddenInput(), required=False)
    date_debut = forms.DateField(
        label="Date de début",
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )
    date_fin = forms.DateField(
        label="Date de fin",
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
    )

    # ── Étape 2 : projet (facultatif) ────────────────────────────────────
    nom_campagne = forms.CharField(
        label="Nom de la campagne / projet", max_length=200, required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ex : Lancement produit été 2026'}),
    )
    message = forms.CharField(
        label="Message / précisions", required=False,
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Précisez vos besoins…'}),
    )

    # ── Étape 3 : coordonnées ────────────────────────────────────────────
    type_client = forms.ChoiceField(
        choices=DemandeReservation.TYPE_CLIENT_CHOICES,
        initial=DemandeReservation.TYPE_CLIENT_NOUVEAU,
        widget=forms.RadioSelect,
        label="Vous êtes",
    )
    reference_client_saisie = forms.CharField(
        max_length=20, required=False, label="Votre référence client",
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'CLI-2026-A3F9K2'}),
    )
    nom_contact = forms.CharField(
        max_length=200, required=False, label="Nom complet",
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Votre nom et prénom', 'autocomplete': 'name'}),
    )
    societe = forms.CharField(
        max_length=200, required=False, label="Nom de la société",
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Nom de votre société', 'autocomplete': 'organization'}),
    )
    email = forms.EmailField(
        required=False, label="Email",
        widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'votre@email.com', 'autocomplete': 'email'}),
    )
    telephone = forms.CharField(
        max_length=30, required=False, label="Téléphone",
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '+226 XX XX XX XX', 'autocomplete': 'tel'}),
    )

    # ── Parsing JSON ids ─────────────────────────────────────────────────
    def _parse_ids(self, raw, field_name):
        if not raw:
            return []
        try:
            ids = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            raise forms.ValidationError("Sélection invalide.")
        if not isinstance(ids, list):
            raise forms.ValidationError("Sélection invalide.")
        return ids

    def clean_faces_selectionnees(self):
        return self._parse_ids(self.cleaned_data.get('faces_selectionnees'), 'faces_selectionnees')

    def clean_supports_selectionnees(self):
        return self._parse_ids(self.cleaned_data.get('supports_selectionnees'), 'supports_selectionnees')

    def clean(self):
        cleaned = super().clean()
        faces_ids    = cleaned.get('faces_selectionnees') or []
        supports_ids = cleaned.get('supports_selectionnees') or []
        type_client  = cleaned.get('type_client', DemandeReservation.TYPE_CLIENT_NOUVEAU)
        reference    = (cleaned.get('reference_client_saisie') or '').strip()

        # ── Sélection obligatoire ──────────────────────────────────────
        if not faces_ids and not supports_ids:
            raise forms.ValidationError("Veuillez sélectionner au moins un emplacement sur la carte.")

        # ── Dates ─────────────────────────────────────────────────────
        date_debut = cleaned.get('date_debut')
        date_fin   = cleaned.get('date_fin')
        if date_debut and date_fin:
            if date_fin <= date_debut:
                self.add_error('date_fin', "La date de fin doit être postérieure à la date de début.")
            if date_debut < timezone.now().date():
                self.add_error('date_debut', "La date de début ne peut pas être dans le passé.")

        # ── Vérification existence + disponibilité ─────────────────────
        faces = list(
            FacePanneau.objects.filter(
                pk__in=faces_ids,
                support__actif=True,
            ).select_related('support')
        )
        if len(faces) != len(set(faces_ids)):
            raise forms.ValidationError("Une ou plusieurs faces sélectionnées sont introuvables.")
        supports = list(Support.objects.filter(pk__in=supports_ids, actif=True))
        if len(supports) != len(set(supports_ids)):
            raise forms.ValidationError("Un ou plusieurs écrans sélectionnés sont introuvables.")
        if date_debut and date_fin and not self.errors:
            indisponibles = [
                f"{face.support.code} Face {face.label}"
                for face in faces
                if not face.is_disponibles(date_debut, date_fin)
            ]
            if indisponibles:
                raise forms.ValidationError(
                    "Les emplacements suivants ne sont plus disponibles sur cette période : "
                    + ", ".join(indisponibles)
                )

        # ── Coordonnées selon type_client ─────────────────────────────
        if type_client == DemandeReservation.TYPE_CLIENT_EXISTANT:
            if not reference:
                self.add_error('reference_client_saisie', "Merci de renseigner votre référence client (ex: CLI-2026-A3F9K2).")
        else:
            for field, msg in [
                ('nom_contact', "Ce champ est obligatoire."),
                ('societe', "Ce champ est obligatoire."),
                ('email', "Ce champ est obligatoire."),
                ('telephone', "Ce champ est obligatoire."),
            ]:
                if not cleaned.get(field):
                    self.add_error(field, msg)

        cleaned['faces_uuids']    = faces_ids
        cleaned['supports_uuids'] = supports_ids
        cleaned['accepte_contact'] = True
        return cleaned


class SuiviDemandeForm(forms.Form):
    reference = forms.CharField(
        max_length=50,
        label="Référence de la demande",
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'DEM-2026-A3F9K2',
        }),
    )
    email = forms.EmailField(
        label="Email utilisé lors de la demande",
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'vous@exemple.com',
        }),
    )

    def clean(self):
        cleaned = super().clean()
        reference = cleaned.get('reference', '').strip()
        email = cleaned.get('email', '').strip().lower()

        if reference and email:
            from campaigns.models import DemandeReservation
            demande = DemandeReservation.objects.filter(
                reference__iexact=reference,
                email__iexact=email,
            ).first()
            if not demande:
                raise forms.ValidationError(
                    "Aucune demande ne correspond à cette référence et cet "
                    "email. Vérifiez votre saisie ou contactez notre service "
                    "client."
                )
            cleaned['demande'] = demande

        return cleaned



class ContactForm(forms.Form):
    nom = forms.CharField(
        label="Nom *",
        max_length=200,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Votre nom',
        }),
    )
    email = forms.EmailField(
        label="Email *",
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'vous@exemple.com',
        }),
    )
    telephone = forms.CharField(
        label="Téléphone",
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': '+226 70 00 00 00',
        }),
    )
    objet = forms.CharField(
        label="Objet *",
        max_length=200,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Demande de renseignements…',
        }),
    )
    message = forms.CharField(
        label="Message *",
        widget=forms.Textarea(attrs={
            'class': 'form-control',
            'rows': 6,
            'placeholder': 'Votre message…',
        }),
    )

    def clean_email(self):
        return self.cleaned_data.get('email', '').strip().lower()
