import warnings
from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone
from PIL import Image

from campaigns.models import LigneCampagne
from .models import PigeFichier

MAX_IMAGE_SIZE = 10 * 1024 * 1024
MAX_VIDEO_SIZE = 50 * 1024 * 1024
MAX_FILES_PER_UPLOAD = 20
ALLOWED_IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp'}
ACCEPT_PREUVES = '.jpg,.jpeg,.png,.webp,.mp4'


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.FileField):
    widget = MultipleFileInput

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', MultipleFileInput(attrs={
            'multiple': True,
            'accept': ACCEPT_PREUVES,
            'class': 'form-control',
        }))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        if not data:
            if self.required:
                raise ValidationError(self.error_messages['required'], code='required')
            return []

        files = list(data) if isinstance(data, (list, tuple)) else [data]
        if len(files) > MAX_FILES_PER_UPLOAD:
            raise ValidationError(
                f"Vous pouvez envoyer au maximum {MAX_FILES_PER_UPLOAD} fichiers par envoi."
            )

        cleaned_files = []
        for uploaded_file in files:
            cleaned_file = super().clean(uploaded_file, initial)
            if Path(cleaned_file.name).suffix.lower() == '.mp4':
                self._validate_video(cleaned_file)
            else:
                self._validate_image(cleaned_file)
            cleaned_files.append(cleaned_file)
        return cleaned_files

    @staticmethod
    def _validate_video(uploaded_file):
        if uploaded_file.size > MAX_VIDEO_SIZE:
            raise ValidationError("Chaque vidéo MP4 doit faire 50 Mo maximum.")
        try:
            header = uploaded_file.read(12)
            if len(header) != 12 or header[4:8] != b'ftyp' or header[8:12] == b'qt  ':
                raise ValidationError("Choisissez un fichier vidéo MP4 valide.")
        finally:
            uploaded_file.seek(0)

    @staticmethod
    def _validate_image(uploaded_file):
        extension = Path(uploaded_file.name).suffix.lower()
        if extension not in ALLOWED_IMAGE_EXTENSIONS:
            raise ValidationError(
                "Formats acceptés : JPG, JPEG, PNG, WEBP et MP4."
            )
        if uploaded_file.size > MAX_IMAGE_SIZE:
            raise ValidationError(
                f"Chaque photo doit faire 10 Mo maximum : {uploaded_file.name}."
            )

        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                uploaded_file.seek(0)
                with Image.open(uploaded_file) as image:
                    if image.format not in {'JPEG', 'PNG', 'WEBP'}:
                        raise ValidationError(
                            f"Le fichier {uploaded_file.name} n'est pas une image JPG, PNG ou WEBP valide."
                        )
                    image.verify()
                uploaded_file.seek(0)
                with Image.open(uploaded_file) as image:
                    image.load()
        except ValidationError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning, OSError, ValueError) as exc:
            raise ValidationError(
                f"Impossible de lire l'image {uploaded_file.name}. Vérifiez le fichier."
            ) from exc
        finally:
            uploaded_file.seek(0)


class PigesUploadForm(forms.Form):
    ligne = forms.ModelChoiceField(
        queryset=LigneCampagne.objects.none(),
        label="Support ou emplacement de la campagne",
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    date_prise = forms.DateField(
        label="Date de prise de vue",
        initial=timezone.localdate,
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date'}),
    )
    photos = MultipleImageField(
        label="Photos ou vidéos de preuve",
        help_text="JPG, JPEG, PNG ou WEBP (10 Mo par photo) ou MP4 (50 Mo par vidéo), 20 fichiers par envoi.",
    )

    def __init__(self, *args, campagne, pose=None, par_face=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.pose = pose
        if pose:
            del self.fields['ligne']
            return
        campagne_ids = [campagne.pk]
        if campagne.est_mere:
            campagne_ids.extend(campagne.sous_campagnes.values_list('pk', flat=True))
        lignes = (
            LigneCampagne.objects.filter(campagne_id__in=campagne_ids)
            .select_related('support', 'face__support', 'emplacement__marche')
        )
        piges_existantes = PigeFichier.objects.filter(campagne_id__in=campagne_ids)
        lignes_couvertes = piges_existantes.exclude(ligne_id__isnull=True).values_list(
            'ligne_id', flat=True,
        )
        piges_par_support = piges_existantes.filter(ligne__isnull=True) if par_face else piges_existantes
        supports_couverts = set(piges_par_support.exclude(support_id__isnull=True).values_list(
            'support_id', flat=True,
        ))
        if not par_face:
            supports_couverts.update(
                piges_existantes.exclude(ligne__support_id__isnull=True).values_list(
                    'ligne__support_id', flat=True,
                )
            )
            supports_couverts.update(
                piges_existantes.exclude(ligne__face__support_id__isnull=True).values_list(
                    'ligne__face__support_id', flat=True,
                )
            )
        lignes = lignes.exclude(pk__in=lignes_couvertes)
        if supports_couverts:
            lignes = lignes.exclude(
                Q(support_id__in=supports_couverts)
                | Q(face__support_id__in=supports_couverts)
            )
        self.fields['ligne'].queryset = lignes.order_by(
            'campagne__nom', 'support__ville', 'support__nom', 'emplacement__code',
        )
        self.fields['ligne'].label_from_instance = self._label_ligne

    def clean_date_prise(self):
        date_prise = self.cleaned_data['date_prise']
        if self.pose and (
            date_prise > timezone.localdate()
            or (self.pose.date_pose and date_prise < self.pose.date_pose)
        ):
            raise ValidationError("La prise de vue doit avoir lieu entre la date de pose et aujourd’hui.")
        return date_prise

    @staticmethod
    def _label_ligne(ligne):
        if ligne.support_id:
            support = ligne.support
            label = f"{support.ville or 'Ville non renseignée'} · {support.code} · {support.nom}"
            if ligne.face_id:
                label += f" — Face {ligne.face.label}"
            return label
        if ligne.emplacement_id:
            return (
                f"{ligne.emplacement.marche.ville or 'Ville non renseignée'} · "
                f"{ligne.emplacement.marche.nom} · {ligne.emplacement.code}"
            )
        return str(ligne)


class PigesLotForm(forms.Form):
    date_prise = PigesUploadForm.base_fields['date_prise']

    def __init__(self, *args, cibles, par_pose, **kwargs):
        super().__init__(*args, **kwargs)
        self.cibles = cibles
        self.par_pose = par_pose
        for nom in cibles:
            self.fields[nom] = MultipleImageField(required=False)

    def clean_date_prise(self):
        date = self.cleaned_data['date_prise']
        if date > timezone.localdate():
            raise ValidationError('La date de prise de vue ne peut pas être future.')
        return date

    def clean(self):
        data = super().clean()
        if any(nom not in self.cibles for nom in self.files):
            raise ValidationError('Déposez les fichiers sur les faces ou emplacements affichés.')
        selection = {nom: data[nom] for nom in self.cibles if data.get(nom)}
        if not selection and not self.errors:
            raise ValidationError('Ajoutez au moins un fichier.')
        if sum(map(len, selection.values())) > MAX_FILES_PER_UPLOAD:
            raise ValidationError(f'Envoyez au maximum {MAX_FILES_PER_UPLOAD} fichiers par dépôt.')
        date = data.get('date_prise')
        if self.par_pose and date:
            for nom in selection:
                date_pose = self.cibles[nom].date_pose
                if date_pose and date < date_pose:
                    self.add_error(nom, 'La prise de vue doit avoir lieu le jour de la pose ou après.')
        return data


class PigeFichierMetadataForm(forms.ModelForm):
    class Meta:
        model = PigeFichier
        fields = ['date_prise']
        widgets = {
            'date_prise': forms.DateInput(attrs={
                'class': 'form-control',
                'type': 'date',
            }),
        }
        labels = {'date_prise': "Date de prise de vue"}

    def clean_date_prise(self):
        date_prise = self.cleaned_data['date_prise']
        if self.instance.pose_id and self.instance.pose.date_pose and (
            date_prise < self.instance.pose.date_pose or date_prise > timezone.localdate()
        ):
            raise ValidationError("La prise de vue doit avoir lieu entre la date de pose et aujourd’hui.")
        return date_prise
