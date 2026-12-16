# portail/views.py
import json
import logging
from datetime import date, timedelta

from django.conf import settings
from inventory.confrere_catalogue import lignes_recap_confreres
from campaigns.confrere_disponibilite import verifier_disponibilite_confreres
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView
from django.views.generic import ListView, DetailView, DeleteView, TemplateView, FormView, View
from django.utils.safestring import mark_safe
from campaigns.models import (
    Campagne,
    Client,
    DemandeReservation,
    LigneCampagne,
    Reservation,
    ReservationLigne,
    STATUT_EN_ATTENTE,
    STATUT_CONFIRMEE,
)
from core.mixins import all_records_page
from inventory.models import (
    EcranNumerique, FacePanneau, FormatSupport, Support, format_sort_key,
)

from .forms import *

logger = logging.getLogger(__name__)

# ── Constantes ────────────────────────────────────────────────────────────────
GEOJSON_CACHE_KEY     = 'portail_geojson'
GEOJSON_CACHE_TIMEOUT = 300   # 5 minutes
COMPTEURS_CACHE_KEY   = 'portail_compteurs'
COMPTEURS_CACHE_TIMEOUT = 120  # 2 minutes


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def _color_for_support(support, faces_data):
    """Retourne la couleur Leaflet selon le statut consolidé des faces."""
    if support.type_support == 'ecran':
        return '#3b82f6'   # bleu — écran

    statuts = [f['statut'] for f in faces_data]
    if all(s == 'panne' for s in statuts):
        return '#6b7280'   # gris — tout en panne
    if all(s in ('occupe', 'panne') for s in statuts):
        return '#ef4444'   # rouge — tout occupé
    if any(s == 'libre' for s in statuts):
        return '#22c55e'   # vert — au moins une face libre
    return '#f97316'       # orange — toutes réservées


def _get_compteurs():
    """Retourne les 4 compteurs de la page d'accueil (avec cache)."""
    cached = cache.get(COMPTEURS_CACHE_KEY)
    if cached:
        return cached

    today = timezone.localdate()
    supports = Support.objects.filter(actif=True)
    nb_supports = supports.filter(type_support='panneau').count()
    nb_ecrans   = supports.filter(type_support='ecran').count()
    nb_villes   = supports.values('ville').distinct().count()

    # Faces libres = faces dont aucune LigneCampagne ni ReservationLigne active
    faces_occupees_ids = set(
        LigneCampagne.objects.filter(
            campagne__date_debut__lte=today,
            campagne__date_fin__gte=today,
            campagne__statut__in=['en_cours', 'a_venir'],
            face__isnull=False,
        ).values_list('face_id', flat=True)
    )
    faces_reservees_ids = set(
        ReservationLigne.objects.filter(
            reservation__date_fin__gte=timezone.now(),
            reservation__statut__in=[STATUT_EN_ATTENTE, STATUT_CONFIRMEE],
        ).values_list('face_id', flat=True)
    )
    nb_libres = FacePanneau.objects.filter(
        support__actif=True,
        support__type_support='panneau',
        etat__in=Support.ETATS_OPERATIONNELS,
    ).exclude(
        pk__in=faces_occupees_ids | faces_reservees_ids
    ).count()

    result = {
        'nb_supports': nb_supports,
        'nb_ecrans':   nb_ecrans,
        'nb_libres':   nb_libres,
        'nb_villes':   nb_villes,
    }
    cache.set(COMPTEURS_CACHE_KEY, result, COMPTEURS_CACHE_TIMEOUT)
    return result


# ══════════════════════════════════════════════════════════════════════════════
# Pages publiques
# ══════════════════════════════════════════════════════════════════════════════

# portail/views.py
"""
Vue "Vitrine" — Page d'accueil de la régie publicitaire.

Affiche, pour chaque ville où la régie est implantée, une carte récapitulative :
- image d'illustration de la ville
- nombre total de faces publicitaires (panneaux + écrans)
- nombre de faces actuellement libres
- répartition des faces par type de support (ex: "4m × 3m — Standard": 86, ...)

Hypothèse de structure de données (la "face" est l'unité commerciale vendable) :
- Un panneau statique (Support.type_support == 'panneau') se décompose en N
  FacePanneau (en général Face A / Face B). Chaque face est libre ou non
  selon FacePanneau.is_disponible().
- Un écran numérique (Support.type_support == 'ecran') n'a pas de sous-faces :
  le Support lui-même constitue une face unique, libre si Support.is_occupe()
  est False.
"""

from collections import defaultdict

from django.views import View
from django.shortcuts import render
from django.conf import settings




# ──────────────────────────────────────────────────────────────────────────
# Configuration des illustrations par ville.
# À terme, ceci peut devenir un champ `image` sur un modèle "Ville" dédié.
# En attendant, on mappe ici un chemin static + une valeur de repli.
# ──────────────────────────────────────────────────────────────────────────
VILLE_IMAGES = {
    'Koudougou': 'img/villes/177704_891_Image1.jpg',
    'Ouagadougou': 'img/villes/image1 (6).jfif',
    'Bobo-Dioulasso':     'img/villes/image1 (5).jfif',
}
VILLE_IMAGE_DEFAUT = 'img/villes/default.jpg'

# ── NOUVEAU : image spécifique par couple (ville, code_format) ─────────────
# Clé = (nom_ville, code_format) → chemin de l'image (relatif à /static/).
# Si un couple n'est pas défini ici, on retombe sur VILLE_IMAGES[ville],
# puis sur VILLE_IMAGE_DEFAUT en dernier recours.
#
# Exemples (à compléter avec vos vraies images) :
# VILLE_FORMAT_IMAGES = {
#     ('Ouagadougou', '4x3'):    'img/formats/ouaga-4x3.jpg',
#     ('Ouagadougou', 'gm-5x4'): 'img/formats/ouaga-geant.jpg',
#     ('Bobo-Dioulasso', '4x3'): 'img/formats/bobo-4x3.jpg',
# }
VILLE_FORMAT_IMAGES = {
    # À compléter : (nom_ville, code_format): 'img/formats/xxx.jpg',
    ('Ouagadougou', '4x3'):    'img/formats/ouaga-4x3-removebg-preview.png',
    ('Ouagadougou', '4x5'): 'img/formats/4x5-removebg-preview.png',
    ('Ouagadougou', '8x5'): 'img/formats/8x5-removebg-preview.png',
    ('Ouagadougou', '10x4'): 'img/formats/10x4-removebg-preview.png',
    #('Ouagadougou', '12x4'): 'img/formats/12x4-removebg-preview.png',
    ('Ouagadougou', '6x4'): 'img/formats/ecran-removebg-preview.png',
    ('Bobo-Dioulasso', '4x3'): 'img/formats/ouaga-4x3-removebg-preview.png',
}


def get_support_image(ville: str, format_code: str) -> str:
    """
    Retourne l'image la plus précise disponible pour ce couple ville/format :
    1) l'image spécifique au (ville, format) si définie,
    2) sinon l'image générique de la ville,
    3) sinon l'image par défaut.
    """
    cle = (ville, format_code or '')
    if cle in VILLE_FORMAT_IMAGES:
        return VILLE_FORMAT_IMAGES[cle]
    return VILLE_IMAGES.get(ville, VILLE_IMAGE_DEFAUT)


from collections import defaultdict
from django.views import View
from django.shortcuts import render

# Catégories pour lesquelles on liste les supports individuellement
# (au lieu de les regrouper par format/dimensions)
CATEGORIES_INDIVIDUELLES = {'Écran', 'Marché'}


def _label_support(support: Support, formats_map: dict) -> tuple[str, dict]:
    """
    Retourne (categorie, label_data) pour regrouper les stats.
    label_data est un dictionnaire contenant les clés :
    - 'superficie' : ex "45m²" ou ""
    - 'dimensions' : ex "9x5" ou "Écran Numérique"
    - 'valeur_tri' : float pour trier du plus petit au plus grand
    """
    if support.type_support == Support.TYPE_ECRAN:
        label_data = {
            'superficie': "",
            'dimensions': support.nom or support.code,
            'valeur_tri': 0.0
        }
        return 'Écran', label_data

    if support.is_dans_marche:
        label_data = {
            'superficie': "",
            'dimensions': support.nom or support.code,
            'valeur_tri': 0.0
        }
        return 'Marché', label_data

    if support.type_support == Support.TYPE_PANNEAU:
        if support.format:
            fs = formats_map.get(support.format)
            if fs:
                categorie = fs.categorie or 'Autres'
                superficie_str = f"{fs.superficie:g}m²" if fs.superficie else ""
                valeur_tri = float(fs.superficie) if fs.superficie else 0.0

                label_data = {
                    'superficie': superficie_str,
                    'dimensions': f"({fs.code})",
                    'valeur_tri': valeur_tri
                }
                return categorie, label_data

        label_data = {
            'superficie': "",
            'dimensions': "Panneau (format non défini)",
            'valeur_tri': 0.0
        }
        return 'Autres', label_data

def _get_compteurs() -> dict:
    supports = (
        Support.objects
        .filter(actif=True)
        .select_related('ecran_info', 'emplacement__marche')
        .prefetch_related('faces')
    )

    formats_map = {f.code: f for f in FormatSupport.objects.all()}

    villes = defaultdict(lambda: {
        'total_faces': 0,
        'faces_libres': 0,
        'categories': defaultdict(lambda: defaultdict(lambda: {'total': 0, 'libre': 0, 'code': ''})),
        # Pour les catégories "Écran" / "Marché" : liste de supports individuels
        'categories_individuelles': defaultdict(list),
    })

    formats_utilises = set()

    for support in supports:
        ville = support.ville or 'Non renseignée'
        data = villes[ville]
        categorie, label_data = _label_support(support, formats_map)

        if support.type_support == Support.TYPE_PANNEAU:
            code_format = support.format
        else:
            code_format = getattr(getattr(support, 'ecran_info', None), 'cellule', '')

        if code_format:
            formats_utilises.add(code_format)

        # ── Cas spécial : Écran ou Marché → liste individuelle des supports ──
        if support.type_support == Support.TYPE_ECRAN or support.is_dans_marche:
            if support.type_support == Support.TYPE_ECRAN:
                entries = [(
                    None,
                    not support.is_occupe()
                    and support.etat in Support.ETATS_OPERATIONNELS,
                )]
            else:
                faces = list(support.faces.all())
                entries = [
                    (
                        face,
                        face.etat in Support.ETATS_OPERATIONNELS
                        and face.is_disponibles(),
                    )
                    for face in faces
                ] or [(None, False)]

            for face, support_libre in entries:
                data['total_faces'] += 1
                if support_libre:
                    data['faces_libres'] += 1

                face_label = face.get_label_display() if face else ''
                data['categories_individuelles'][categorie].append({
                    'id': face.pk if face else support.pk,
                    'code': support.code,
                    'nom': support.nom,
                    'quartier': support.quartier,
                    'adresse': support.adresse,
                    'marche': support.marche.nom if support.is_dans_marche else None,
                    'emplacement_code': support.emplacement.code if support.is_dans_marche else None,
                    'face_label': face_label,
                    'total': 1,
                    'count': 1,
                    'libre': 1 if support_libre else 0,
                    'occupe': 0 if support_libre else 1,
                    'dimensions': support.nom or support.code,
                    'superficie': '',
                    'format': '',
                    'image_url': get_support_image(ville, code_format),
                })
            continue

        # ── Cas général : regroupement par format ──────────────────────────
        group_key = (label_data['superficie'], label_data['dimensions'], label_data['valeur_tri'])

        faces = list(support.faces.all())
        if not faces:
            data['total_faces'] += 1
            entry = data['categories'][categorie][group_key]
            entry['total'] += 1
            entry['code'] = code_format
            continue

        for face in faces:
            data['total_faces'] += 1
            entry = data['categories'][categorie][group_key]
            entry['total'] += 1
            entry['code'] = code_format

            face_libre = (
                face.etat in Support.ETATS_OPERATIONNELS
                and face.is_disponibles()
            )
            if face_libre:
                data['faces_libres'] += 1
                entry['libre'] += 1

    villes_stats = []
    total_faces_reseau = 0
    total_faces_libres_reseau = 0

    # ── Stats globales par catégorie (groupées + individuelles) ────────────
    categories_globales = defaultdict(lambda: {'total': 0, 'libre': 0})
    for data in villes.values():
        for categorie, group_keys in data['categories'].items():
            for group_key, counts in group_keys.items():
                categories_globales[categorie]['total'] += counts['total']
                categories_globales[categorie]['libre'] += counts['libre']
        for categorie, items in data['categories_individuelles'].items():
            for item in items:
                categories_globales[categorie]['total'] += item['total']
                categories_globales[categorie]['libre'] += item['libre']

    categories_stats = [
        {
            'categorie': categorie,
            'total': stats['total'],
            'libre': stats['libre'],
            'occupe': stats['total'] - stats['libre'],
        }
        for categorie, stats in sorted(
            categories_globales.items(), key=lambda kv: -kv[1]['total']
        )
    ]

    for nom_ville, data in villes.items():
        supports_list = []

        # On rassemble catégories groupées + individuelles pour un tri global cohérent
        toutes_categories = [
            (categorie, sum(v['total'] for v in group_keys.values()), 'groupe')
            for categorie, group_keys in data['categories'].items()
        ] + [
            (categorie, sum(item['total'] for item in items), 'individuel')
            for categorie, items in data['categories_individuelles'].items()
        ]
        toutes_categories.sort(key=lambda c: -c[1])

        for categorie, _, mode in toutes_categories:
            if mode == 'groupe':
                group_keys = data['categories'][categorie]
                liste = []
                for group_key, counts in group_keys.items():
                    superficie_val, dimensions_val, valeur_tri = group_key
                    total = counts['total']
                    libre = counts['libre']
                    liste.append({
                        'superficie': superficie_val,
                        'dimensions': dimensions_val,
                        'valeur_tri': valeur_tri,
                        'format': counts['code'],
                        'count': total,
                        'libre': libre,
                        'occupe': total - libre,
                        'image_url': get_support_image(nom_ville, counts['code']),
                    })
                liste.sort(key=lambda item: item['valeur_tri'])

                supports_list.append({
                    'categorie': categorie,
                    'individuel': False,
                    'total': sum(c['total'] for c in group_keys.values()),
                    'libre': sum(c['libre'] for c in group_keys.values()),
                    'occupe': sum(c['total'] - c['libre'] for c in group_keys.values()),
                    'liste': liste,
                })
            else:
                items = sorted(
                    data['categories_individuelles'][categorie],
                    key=lambda it: it['code']
                )
                supports_list.append({
                    'categorie': categorie,
                    'individuel': True,
                    'total': sum(it['total'] for it in items),
                    'libre': sum(it['libre'] for it in items),
                    'occupe': sum(it['occupe'] for it in items),
                    'liste': items,
                })

        villes_stats.append({
            'nom': nom_ville,
            'image_url': VILLE_IMAGES.get(nom_ville, VILLE_IMAGE_DEFAUT),
            'total_faces': data['total_faces'],
            'faces_libres': data['faces_libres'],
            'faces_occupees': data['total_faces'] - data['faces_libres'],
            'supports': supports_list,
        })
        total_faces_reseau += data['total_faces']
        total_faces_libres_reseau += data['faces_libres']

    villes_stats.sort(key=lambda v: -v['total_faces'])

    return {
        'villes_stats': villes_stats,
        'categories_stats': categories_stats,
        'total_faces_reseau': total_faces_reseau,
        'total_faces_libres_reseau': total_faces_libres_reseau,
        'total_faces_occupees_reseau': total_faces_reseau - total_faces_libres_reseau,
        'nb_villes': len(villes_stats),
        'nb_formats': len(formats_utilises),
        'formats_utilises': sorted(
            formats_utilises,
            key=lambda code: format_sort_key(formats_map.get(code) or code),
        ),
    }


class AccueilView(View):
    """Page d'accueil — vitrine publique de la régie publicitaire."""
    template_name = 'portail/vitrine.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })


class AccueilViews(View):
    """Page d'accueil — vitrine publique de la régie publicitaire."""
    template_name = 'portail/vitrine1.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })


class AccueilV2View(View):
    """Vitrine V2 — design éditorial bold."""
    template_name = 'portail/vitrine_v2.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })


class AccueilV3View(View):
    """Vitrine V3 — présentation éditoriale du réseau publicitaire."""
    template_name = 'portail/vitrine_v3.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })
        
class AccueilV4View(View):
    """Vitrine V4 — présentation éditoriale du réseau publicitaire."""
    template_name = 'portail/vitrine_v4.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })

class AccueilV5View(View):
    """Vitrine V5 — composition éditoriale (même contexte que les autres vitrines)."""
    template_name = 'portail/vitrine_v5.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })


class AccueilV6View(View):
    """Vitrine V6 — thème sombre « tableau de bord du réseau » (même contexte que les autres vitrines)."""
    template_name = 'portail/vitrine_v6.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })


class AccueilV7View(View):
    """Vitrine V7 — style affiche / fiches techniques (même contexte que les autres vitrines)."""
    template_name = 'portail/vitrine_v7.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })


class AccueilV8View(View):
    """Vitrine V8 — design inspiré des panneaux et des écrans LED (même contexte que les autres vitrines)."""
    template_name = 'portail/vitrine_v8.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })
        

class AccueilV9View(View):
    """Vitrine V9 — design inspiré des panneaux et des écrans LED (même contexte que les autres vitrines)."""
    template_name = 'portail/vitrine_v9.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })


class AccueilV10View(View):
    """Vitrine V10 — composition éditoriale (même contexte que les autres vitrines)."""
    template_name = 'portail/vitrine_v10.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })


class AccueilV11View(View):
    """Vitrine V11 — composition éditoriale (même contexte que les autres vitrines)."""
    template_name = 'portail/vitrine_v11.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })

class AccueilV12View(View):
    """Vitrine V12 — style noir/blanc minimaliste avec mini-jeu (même contexte que les autres vitrines)."""
    template_name = 'portail/vitrine_v12.html'

    def get(self, request):
        compteurs = _get_compteurs()
        return render(request, self.template_name, {
            **compteurs,
            'oua_center': [12.3714, -1.5197],
        })
        
from django.conf import settings
from django.core.mail import EmailMessage
from django.http import JsonResponse
from django.views import View
import logging

logger = logging.getLogger(__name__)


class ContactFormView(View):
    """Traite le formulaire de contact et envoie un email au staff."""

    SUJETS_LABELS = {
        'demande-reservation': 'Demande de réservation',
        'info-tarif': 'Informations tarifaires',
        'probleme-technique': 'Problème technique',
        'autre': 'Autre',
    }

    def post(self, request):
        nom        = request.POST.get('nom', '').strip()
        email      = request.POST.get('email', '').strip()
        telephone  = request.POST.get('telephone', '').strip()
        societe    = request.POST.get('societe', '').strip()
        sujet      = request.POST.get('sujet', '').strip()
        message    = request.POST.get('message', '').strip()

        if not all([nom, email, sujet, message]):
            return JsonResponse(
                {'success': False, 'error': "Veuillez remplir tous les champs obligatoires."},
                status=400,
            )

        sujet_label = self.SUJETS_LABELS.get(sujet, sujet)

        corps = (
            f"Nouveau message reçu via le formulaire de contact\n\n"
            f"Nom       : {nom}\n"
            f"Société   : {societe or '—'}\n"
            f"Email     : {email}\n"
            f"Téléphone : {telephone or '—'}\n"
            f"Sujet     : {sujet_label}\n\n"
            f"Message :\n{message}\n"
        )

        try:
            email_msg = EmailMessage(
                subject=f"[Contact site] {sujet_label} — {nom}",
                body=corps,
                from_email=email,                  # ← expéditeur = email du visiteur
                to=settings.CONTACT_RECIPIENTS,
                reply_to=[email],
            )
            email_msg.send(fail_silently=False)
        except Exception as exc:
            logger.error("Email formulaire de contact échoué : %s", exc)
            return JsonResponse(
                {'success': False, 'error': "Une erreur est survenue lors de l'envoi. Veuillez réessayer."},
                status=500,
            )

        return JsonResponse({'success': True, 'message': "Votre message a bien été envoyé. Merci !"})


    
class CatalogueView(View):
    template_name = 'portail/catalogue.html'

    def get(self, request):
        today = timezone.now().date()

        # ── Faces libres par format (1 requête) ───────────────────────────
        faces_occupees_ids = set(
            LigneCampagne.objects.filter(
                campagne__date_debut__lte=today,
                campagne__date_fin__gte=today,
                campagne__statut__in=['en_cours', 'a_venir'],
                face__isnull=False,
            ).values_list('face_id', flat=True)
        )
        faces_reservees_ids = set(
            ReservationLigne.objects.filter(
                reservation__date_fin__gte=timezone.now(),
                reservation__statut__in=[STATUT_EN_ATTENTE, STATUT_CONFIRMEE],
            ).values_list('face_id', flat=True)
        )
        indisponibles = faces_occupees_ids | faces_reservees_ids

        # ── Formats distincts avec stats ──────────────────────────────────
        formats_raw = (
            Support.objects
            .filter(type_support='panneau', actif=True)
            .exclude(format='')
            .values('format')
            .annotate(nb_supports=Count('id', distinct=True))
        )
        format_sort_map = {
            format_support.code: format_support
            for format_support in FormatSupport.objects.all()
        }
        formats_raw = sorted(
            formats_raw,
            key=lambda row: format_sort_key(
                format_sort_map.get(row['format']) or row['format']
            ),
        )

        formats_data = []
        for row in formats_raw:
            fmt = row['format']
            supports_fmt = Support.objects.filter(
                type_support='panneau', actif=True, format=fmt
            ).prefetch_related('faces')

            nb_faces_libres = 0
            photos = []
            for s in supports_fmt:
                for f in s.faces.all():
                    if (
                        f.pk not in indisponibles
                        and f.etat in Support.ETATS_OPERATIONNELS
                    ):
                        nb_faces_libres += 1
                if s.photo_principale and len(photos) < 4:
                    photos.append(s.photo_principale.url)

            formats_data.append({
                'format':         fmt,
                'nb_supports':    row['nb_supports'],
                'nb_faces_libres':nb_faces_libres,
                'photos':         photos,
            })

        # ── Écrans ────────────────────────────────────────────────────────
        ecrans = (
            Support.objects
            .filter(type_support='ecran', actif=True)
            .select_related('ecran_info')
        )
        ecrans_photos = [
            s.photo_principale.url
            for s in ecrans if s.photo_principale
        ][:4]

        return render(request, self.template_name, {
            'formats_data':  formats_data,
            'ecrans':        ecrans,
            'ecrans_photos': ecrans_photos,
            'nb_ecrans':     ecrans.count(),
        })


class SupportsListeView(View):
    template_name = 'portail/supports_liste.html'
    def get(self, request):
        fmt         = request.GET.get('format', '').strip()
        type_support= request.GET.get('type', '').strip()
        type_panneau= request.GET.get('type_panneau', '').strip()
        ville       = request.GET.get('ville', '').strip()
        quartier    = request.GET.get('quartier', '').strip()
        dispo       = request.GET.get('dispo', '').strip()
        q           = request.GET.get('q', '').strip()

        qs = (
            Support.objects
            .filter(actif=True)
            .prefetch_related(
                Prefetch(
                    'faces',
                    queryset=FacePanneau.objects.prefetch_related(
                        'lignes_campagne__campagne__client',
                        'lignes_reservation__reservation',
                    )
                )
            )
            .order_by('ville', 'quartier', 'code')
        )

        if type_support:
            qs = qs.filter(type_support=type_support)
        if type_panneau:
            codes = list(FormatSupport.objects.filter(categorie__iexact=type_panneau).values_list('code', flat=True))
            if codes:
                qs = qs.filter(format__in=codes)
            else:
                qs = qs.none()
        if fmt:
            qs = qs.filter(format=fmt)
        if ville:
            qs = qs.filter(ville__iexact=ville)
        if quartier:
            qs = qs.filter(quartier__iexact=quartier)
        if q:
            qs = qs.filter(
                Q(code__icontains=q) |
                Q(adresse__icontains=q) |
                Q(quartier__icontains=q)
            )

        # Enrichir chaque support avec le statut de ses faces
        today = timezone.now()
        supports_enrichis = []
        for support in qs:
            faces_data = []
            for face in support.faces.all():
                statut = face.get_statut(date_debut=today, date_fin=today)
                faces_data.append({'face': face, 'statut': statut})
            support._faces_data = faces_data

            # Filtre disponibilité
            if dispo == 'libre' and not any(f['statut'] == 'libre' for f in faces_data):
                continue
            if dispo == 'occupe' and not any(f['statut'] == 'occupe' for f in faces_data):
                continue

            supports_enrichis.append(support)

        page_obj = all_records_page(supports_enrichis)

        # Données pour les <select> de filtres
        filter_kwargs = {'actif': True}
        if type_support:
            filter_kwargs['type_support'] = type_support

        villes = sorted({v for v in Support.objects.filter(**filter_kwargs).values_list('ville', flat=True) if v})
        quartiers = sorted({v for v in Support.objects.filter(
            **({**filter_kwargs, **({'ville': ville} if ville else {})})
        ).values_list('quartier', flat=True) if v})
        format_codes = {
            value for value in Support.objects.filter(
                **filter_kwargs,
            ).exclude(format='').values_list('format', flat=True)
            if value
        }
        format_sort_map = {
            format_support.code: format_support
            for format_support in FormatSupport.objects.filter(code__in=format_codes)
        }
        formats = sorted(
            format_codes,
            key=lambda code: format_sort_key(format_sort_map.get(code) or code),
        )

        return render(request, self.template_name, {
            'page_obj':  page_obj,
            'villes':    villes,
            'quartiers': quartiers,
            'formats':   formats,
            'fmt':       fmt,
            'ville':     ville,
            'quartier':  quartier,
            'dispo':     dispo,
            'q':         q,
        })


class SupportDetailView(DetailView):
    model = Support
    template_name = 'portail/support_detail.html'
    context_object_name = 'support'
    pk_url_kwarg = 'uuid'

    def get_object(self, queryset=None):
        """
        On centralise la récupération de l'objet ici pour éviter les conflits 
        et intercepter la 404 avant le chargement du contexte.
        """
        uuid_val = self.kwargs.get(self.pk_url_kwarg)
        
        # Si l'utilisateur est un client, on restreint la recherche à ses campagnes
        if self.request.user.is_authenticated and getattr(self.request.user, 'is_client', False):
            client = getattr(self.request.user, 'client_profile', None)
            if client is None:
                raise PermissionDenied
            
            # NOTE : Si vous voulez qu'un client puisse voir TOUS les panneaux pour réserver,
            # supprimez le filtre .filter(...) ci-dessous et mettez juste Support.objects.all()
            return get_object_or_404(
                Support.objects.filter(
                    actif=True,
                    lignes_campagne__campagne__client=client,
                ).distinct(),
                uuid=uuid_val
            )
        
        # Sinon (Staff / Admin), on récupère le support normalement par son UUID
        return get_object_or_404(Support, uuid=uuid_val)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        # On récupère l'objet déjà validé par get_object()
        support = self.object

        # Client courant pour get_statut (None si staff)
        client_courant = getattr(self.request.user, 'client_profile', None)

        today = timezone.localdate()
        now   = timezone.now()

        # ── Campagnes actives et historique ───────────────────────────────
        lignes_actives = LigneCampagne.objects.filter(
            support=support,
            campagne__date_debut__lte=today,
            campagne__date_fin__gte=today,
        ).select_related('campagne__client', 'face')

        historique = LigneCampagne.objects.filter(
            support=support,
            campagne__date_fin__lt=today,
        ).select_related('campagne__client').order_by('-campagne__date_fin')[:10]
        
        reservations = ReservationLigne.objects.filter(
            support=support,
            reservation__date_fin__gte=timezone.now(),
            reservation__statut__in=['en_attente', 'confirmee'],
        ).select_related('reservation__client').order_by('reservation__date_debut')

        # ── Informations générales ─────────────────────────────────────────
        info_rows = [
            ('Code',         support.code),
            ('Type',         support.get_type_support_display()),
            ('Ville',        support.ville or '—'),
            ('Quartier',     support.quartier or '—'),
            ('Installation', support.date_installation.strftime('%d/%m/%Y') if support.date_installation else '—'),
        ]

        # ── Maintenances ──────────────────────────────────────────────────
        maintenances = support.maintenances.order_by('-date_intervention')[:4]

        ecran       = None
        ecran_stats = []
        spots_data  = []
        ecran_programme_data = []

        # ── Logique spécifique PANNEAU ────────────────────────────────────
        if support.type_support == 'panneau':
            if support.format:
                info_rows.append(('Format',     support.get_format_display()))
                info_rows.append(('Dimensions', support.dimensions))
                info_rows.append(('Surface',    support.surface_m2))
                info_rows.append(('Type',       support.type_panneau))

            for face in support.faces.all():
                statut = face.get_statut(
                    date_debut=now,
                    client=client_courant
                )
                status_icon = (
                    'bi-check2'    if statut == 'libre'   else
                    'bi-broadcast' if statut == 'reserve' else
                    'bi-x-circle'
                )
                status_class = (
                    'bs-disponible' if statut == 'libre'   else
                    'bs-reserve'    if statut == 'reserve' else
                    'bs-occupe'
                )
                status_label = (
                    'Disponible' if statut == 'libre'   else
                    'Réservé'    if statut == 'reserve' else
                    'Occupé'
                )

                badge = mark_safe(
                    f'<span class="badge-status {status_class}">'
                    f'<i class="bi {status_icon} me-1"></i>{status_label}</span>'
                )
                notes     = f' — {face.notes}' if face.notes else ''
                face_info = mark_safe(
                    f'{face.get_eclairage_display()}{notes} {badge}'
                )
                info_rows.append((f'Face {face.label}', face_info))

        # ── Logique spécifique ÉCRAN ──────────────────────────────────────
        elif support.type_support == 'ecran':
            ecran = getattr(support, 'ecran_info', None)

            if ecran:
                h_allumage   = ecran.heure_allumage.strftime('%H:%M') if ecran.heure_allumage else '00:00'
                h_extinction = ecran.heure_extinction.strftime('%H:%M') if ecran.heure_extinction else '00:00'
                plage_str    = f'{h_allumage} – {h_extinction}'
                taux         = ecran.taux_occupation_pourcentage()

                info_rows += [
                    ('Résolution',      ecran.get_resolution_display()),
                    ('Cellule',         f'{ecran.cellule}'),
                    ('Type écran',      ecran.get_type_ecran_display()),
                    ('Plage diffusion', plage_str),
                    ('Occupation',      f'{taux}%'),
                ]

                ecran_stats = [
                    ('Résolution', 'bi-aspect-ratio', ecran.get_resolution_display(), 'var(--text)'),
                    ('Cellule',    'bi-tv',           f'{ecran.cellule}',              'var(--text)'),
                    ('Occupation', 'bi-pie-chart',    f'{taux}%',                      'var(--color-primary)'),
                    ('Diffusion',  'bi-clock',        plage_str,                       'var(--color-primary)'),
                ]

                date_fin_telemetrie = today + timedelta(days=30)
                lignes_telemetrie = LigneCampagne.objects.filter(
                    support=support,
                    campagne__statut__in=[
                        Campagne.STATUT_EN_COURS,
                        Campagne.STATUT_A_VENIR,
                    ],
                    campagne__date_debut__lte=date_fin_telemetrie,
                    campagne__date_fin__gte=today,
                ).filter(
                    Q(date_debut__lte=date_fin_telemetrie)
                    | Q(date_debut__isnull=True)
                ).filter(
                    Q(date_fin__gte=today) | Q(date_fin__isnull=True)
                ).select_related(
                    'campagne__client', 'campagne', 'support'
                ).prefetch_related('campagne__pauses')

                for ligne in lignes_telemetrie:
                    spots_data.append({
                        'id':       ligne.pk,
                        'name':     f"{ligne.campagne.client.nom} — {ligne.campagne.nom}",
                        'dur':      EcranNumerique.DUREE_SPOT_SECONDES,
                        'interval': ligne.get_frequence_effective() or 0,
                        'windows':  ligne.get_tranches_effective() or '',
                        'start':    max(
                            ligne.date_debut or ligne.campagne.date_debut,
                            ligne.campagne.date_debut,
                        ).isoformat(),
                        'end':      min(
                            ligne.date_fin or ligne.campagne.date_fin,
                            ligne.campagne.date_fin,
                        ).isoformat(),
                        'visuals':  ligne.campagne.get_nombre_visuels_effective(),
                        'pauses':   [
                            {
                                'start': pause.date_debut.isoformat(),
                                'end': (pause.date_fin or date_fin_telemetrie).isoformat(),
                            }
                            for pause in ligne.campagne.pauses.all()
                            if pause.date_debut <= date_fin_telemetrie
                            and (pause.date_fin is None or pause.date_fin >= today)
                        ],
                    })
                programmes = list(
                    ecran.programmes.prefetch_related('plages').order_by(
                        'date_debut', 'pk'
                    )
                )
                for offset in range(32):
                    jour = today + timedelta(days=offset)
                    programmes_actifs = [
                        programme for programme in programmes
                        if programme.date_debut <= jour
                        and (
                            programme.date_fin is None
                            or programme.date_fin >= jour
                        )
                    ]
                    programme = (
                        max(
                            programmes_actifs,
                            key=lambda item: (item.date_debut, item.pk),
                        )
                        if programmes_actifs else None
                    )
                    plages = (
                        [
                            (plage.heure_debut, plage.heure_fin)
                            for plage in programme.plages.all()
                            if plage.jour_semaine == jour.weekday()
                        ]
                        if programme else
                        [(ecran.heure_allumage, ecran.heure_extinction)]
                    )
                    ecran_programme_data.append({
                        'date': jour.isoformat(),
                        'windows': [
                            [debut.strftime('%H:%M'), fin.strftime('%H:%M')]
                            for debut, fin in plages
                        ],
                    })

        # ── Contexte final ────────────────────────────────────────────────
        context.update({
            'support':        support,
            'lignes_actives': lignes_actives,
            'historique':     historique,
            'maintenances':   maintenances,
            'ecran':          ecran,
            'ecran_stats':    ecran_stats,
            'info_rows':      info_rows,
            'spots_data':     spots_data,
            'ecran_programme_data': ecran_programme_data,
            'reservations':   reservations,
        })
        return context





class ServicesView(TemplateView):
    template_name = 'portail/services.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        ecrans = (
            Support.objects
            .filter(type_support='ecran', actif=True)
            .select_related('ecran_info')
            .order_by('ville', 'code')
        )

        # Compteurs par ville
        stats_villes = (
            Support.objects
            .filter(actif=True)
            .values('ville', 'type_support')
            .annotate(nb=Count('id'))
        )
        villes_data = {}
        for row in stats_villes:
            v = row['ville']
            if v not in villes_data:
                villes_data[v] = {'panneaux': 0, 'ecrans': 0}
            if row['type_support'] == 'panneau':
                villes_data[v]['panneaux'] = row['nb']
            else:
                villes_data[v]['ecrans'] = row['nb']

        # Tableau spots/jour (durée × fréquence)
        durees    = [5, 10, 15, 20]
        frequences= [60, 120, 300, 600]  # secondes
        heures_jour = 17  # 06h-23h
        tableau_spots = []
        for d in durees:
            row = {'duree': d, 'cols': []}
            for f in frequences:
                spots = round((3600 / f) * heures_jour)
                row['cols'].append(spots)
            tableau_spots.append(row)

        ctx.update({
            'ecrans':        ecrans,
            'villes_data':   villes_data,
            'tableau_spots': tableau_spots,
            'freq_labels':   ['1 min', '2 min', '5 min', '10 min'],
        })
        return ctx


class ContactView(View):
    template_name = 'portail/contact.html'

    def get(self, request):
        return render(request, self.template_name, {'form': ContactForm()})

    def post(self, request):
        form = ContactForm(request.POST)
        if form.is_valid():
            d = form.cleaned_data
            try:
                # Email au staff
                send_mail(
                    subject=f"[INTEGRAL] Contact : {d['objet']}",
                    message=(
                        f"De : {d['nom']} <{d['email']}>\n"
                        f"Tél : {d.get('telephone', '—')}\n\n"
                        f"Objet : {d['objet']}\n\n"
                        f"Message :\n{d['message']}"
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[settings.CONTACT_EMAIL],
                    fail_silently=False,
                )
                # Email de confirmation au visiteur
                send_mail(
                    subject="Votre message a bien été reçu — Régie INTEGRAL",
                    message=(
                        f"Bonjour {d['nom']},\n\n"
                        "Nous avons bien reçu votre message et reviendrons vers vous "
                        "dans les meilleurs délais.\n\n"
                        "Cordialement,\nL'équipe Régie INTEGRAL"
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[d['email']],
                    fail_silently=True,
                )
            except Exception as exc:
                logger.error("Erreur envoi email contact : %s", exc)

            return redirect('portail:contact_confirmation')

        return render(request, self.template_name, {'form': form})


class ContactConfirmationView(TemplateView):
    template_name = 'portail/contact_confirmation.html'


# ══════════════════════════════════════════════════════════════════════════════
# Wizard réservation
# ══════════════════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════════════════
# Wizard réservation
# ══════════════════════════════════════════════════════════════════════════════
import json
import logging
from datetime import date as date_type

from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.shortcuts import render, redirect, get_object_or_404
from django.views import View

from campaigns.models import DemandeReservation
from .forms import Etape1Form, Etape2Form, Etape3Form, ReserverUniquForm

logger = logging.getLogger(__name__)


import json
from django.shortcuts import render, redirect, get_object_or_404
from django.views import View
# Assurez-vous d'importer vos modèles et formulaires correctement
# from .models import FacePanneau
# from .forms import Etape1Form

class ReserverEtape1View(View):
    
    """Étape 1 — Sélection des emplacements sur la carte + période souhaitée."""
    template_name = 'portail/reserver_etape1.html'

    def _panier(self, request):
        """Retourne les faces déjà dans le panier session."""
        ids = request.session.get('demande_faces_uuids', [])
        if not ids:
            return []
        return list(
            FacePanneau.objects.filter(
                pk__in=ids,
                support__actif=True,
            )
            .select_related('support')
        )

    def _filtres(self, request):
        """Récupère les filtres de présélection depuis les query params."""
        return {
            'ville': request.GET.get('ville', '').strip(),
            'categorie': request.GET.get('categorie', '').strip(),
            'format': request.GET.get('format', '').strip(),
        }

    def get(self, request):
        # Pré-sélection depuis query param ?face=<id>
        face_id = request.GET.get('face')
        if face_id:
            faces_ids = request.session.get('demande_faces_uuids', [])
            if face_id not in faces_ids:
                faces_ids.append(face_id)
            request.session['demande_faces_uuids'] = faces_ids

        # Filtres venant de la vitrine (ville / catégorie / format)
        filtres = self._filtres(request)

        # Période déjà saisie précédemment (retour en arrière depuis étape 2/3)
        periode = request.session.get('demande_periode', {})
        etape2 = request.session.get('demande_etape2', {})

        form = Etape1Form(initial={
            'faces_selectionnees': json.dumps(
                request.session.get('demande_faces_uuids', [])
            ),
            'supports_selectionnees': json.dumps(
                request.session.get('demande_supports_uuids', [])
            ),
            'date_debut': periode.get('date_debut'),
            'date_fin':   periode.get('date_fin'),
        })
        return render(request, self.template_name, {
            'form':   form,
            'panier': self._panier(request),
            'filtres': filtres,
            'nom_campagne': etape2.get('nom_campagne', ''),
        })

    def post(self, request):
        form = Etape1Form(request.POST)
        if form.is_valid():
            d = form.cleaned_data
            request.session['demande_faces_uuids']    = d['faces_uuids']
            request.session['demande_supports_uuids'] = d['supports_uuids']
            request.session['demande_periode'] = {
                'date_debut': str(d['date_debut']),
                'date_fin':   str(d['date_fin']),
            }
            return redirect('portail:reserver_etape2')

        return render(request, self.template_name, {
            'form':   form,
            'panier': self._panier(request),
            'filtres': self._filtres(request),
            'nom_campagne': request.session.get('demande_etape2', {}).get('nom_campagne', ''),
        })


class ReserverView(View):
    """Réservation en une seule étape (formulaire tout-en-un)."""
    template_name = 'portail/reserver.html'

    def _panier(self, request):
        ids = request.session.get('demande_faces_uuids', [])
        if not ids:
            return []
        return list(
            FacePanneau.objects.filter(
                pk__in=ids,
                support__actif=True,
            ).select_related('support')
        )

    def _filtres(self, request):
        return {
            'ville':     request.GET.get('ville', '').strip(),
            'categorie': request.GET.get('categorie', '').strip(),
            'format':    request.GET.get('format', '').strip(),
        }

    def get(self, request):
        face_id = request.GET.get('face')
        if face_id:
            faces_ids = request.session.get('demande_faces_uuids', [])
            if face_id not in faces_ids:
                faces_ids.append(face_id)
            request.session['demande_faces_uuids'] = faces_ids

        periode = request.session.get('demande_periode', {})
        form = ReserverUniquForm(initial={
            'faces_selectionnees': json.dumps(request.session.get('demande_faces_uuids', [])),
            'supports_selectionnees': json.dumps(request.session.get('demande_supports_uuids', [])),
            'date_debut': periode.get('date_debut'),
            'date_fin':   periode.get('date_fin'),
        })
        return render(request, self.template_name, {
            'form':    form,
            'panier':  self._panier(request),
            'filtres': self._filtres(request),
        })

    def post(self, request):
        form = ReserverUniquForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {
                'form':    form,
                'panier':  self._panier(request),
                'filtres': self._filtres(request),
            })

        d = form.cleaned_data
        faces_ids    = d['faces_uuids']
        supports_ids = d['supports_uuids']
        faces    = list(FacePanneau.objects.filter(
            pk__in=faces_ids,
            support__actif=True,
        ).select_related('support'))
        supports = list(Support.objects.filter(pk__in=supports_ids, actif=True))

        demande = DemandeReservation.objects.create(
            nom_contact             = d.get('nom_contact', ''),
            societe                 = d.get('societe', ''),
            email                   = d.get('email', ''),
            telephone               = d.get('telephone', ''),
            accepte_contact         = True,
            type_client             = d.get('type_client', DemandeReservation.TYPE_CLIENT_NOUVEAU),
            reference_client_saisie = d.get('reference_client_saisie', ''),
            date_debut_souhaitee    = d['date_debut'],
            date_fin_souhaitee      = d['date_fin'],
            nom_campagne            = d.get('nom_campagne', ''),
            message                 = d.get('message', ''),
            statut                  = DemandeReservation.STATUT_NOUVELLE,
        )
        if faces:
            demande.faces_souhaitees.set(faces)
        if supports:
            demande.supports_souhaites.set(supports)

        # Réutilise _send_emails d'une instance temporaire de ReserverEtape3View
        etape2 = {
            'date_debut': str(d['date_debut']),
            'date_fin':   str(d['date_fin']),
            'nom_campagne': d.get('nom_campagne', ''),
            'message':      d.get('message', ''),
        }
        ReserverEtape3View()._send_emails(demande, faces, supports, etape2)

        for key in ('demande_faces_uuids', 'demande_supports_uuids', 'demande_periode', 'demande_etape2'):
            request.session.pop(key, None)

        return redirect('portail:confirmation', uuid=demande.uuid)


class ReserverEtape2View(View):
    """Étape 2 — Détails complémentaires du projet (campagne / message, facultatif)."""
    template_name = 'portail/reserver_etape2.html'

    def _get_selections(self, request):
        faces_ids    = request.session.get('demande_faces_uuids', [])
        supports_ids = request.session.get('demande_supports_uuids', [])
        faces    = list(FacePanneau.objects.filter(
            pk__in=faces_ids,
            support__actif=True,
        ).select_related('support'))
        supports = list(Support.objects.filter(pk__in=supports_ids, actif=True))
        return faces, supports

    def get(self, request):
        faces, supports = self._get_selections(request)
        periode = request.session.get('demande_periode', {})

        if (not faces and not supports) or not periode.get('date_debut'):
            messages.warning(request, "Veuillez d'abord sélectionner des emplacements et une période.")
            return redirect('portail:reserver_etape1')

        initial = request.session.get('demande_etape2', {})
        form = Etape2Form(initial=initial)
        return render(request, self.template_name, {
            'form':     form,
            'faces':    faces,
            'supports': supports,
            'periode':  periode,
        })

    def post(self, request):
        faces, supports = self._get_selections(request)
        form = Etape2Form(request.POST)
        if form.is_valid():
            d = form.cleaned_data
            request.session['demande_etape2'] = {
                'nom_campagne': d.get('nom_campagne', ''),
                'message':      d.get('message', ''),
            }
            return redirect('portail:reserver_etape3')

        return render(request, self.template_name, {
            'form':     form,
            'faces':    faces,
            'supports': supports,
            'periode':  request.session.get('demande_periode', {}),
        })



from datetime import date as date_type

from django.contrib import messages
from django.core.mail import send_mail
from django.conf import settings
from django.shortcuts import redirect, render
from django.views import View


class ReserverEtape3View(View):
    """Étape 3 — Coordonnées du visiteur et soumission finale."""
    template_name = 'portail/reserver_etape3.html'

    def _check_session(self, request):
        faces_ids    = request.session.get('demande_faces_uuids', [])
        supports_ids = request.session.get('demande_supports_uuids', [])
        periode      = request.session.get('demande_periode', {})
        if (not faces_ids and not supports_ids) or not periode.get('date_debut'):
            return False
        return True

    def _get_recap(self, request):
        faces_ids    = request.session.get('demande_faces_uuids', [])
        supports_ids = request.session.get('demande_supports_uuids', [])
        periode      = request.session.get('demande_periode', {})
        etape2_extra = request.session.get('demande_etape2', {})

        faces    = list(FacePanneau.objects.filter(
            pk__in=faces_ids,
            support__actif=True,
        ).select_related('support'))
        supports = list(Support.objects.filter(pk__in=supports_ids, actif=True))

        # Dict reconstruit pour rester compatible avec le template existant
        # (qui attend etape2.date_debut / etape2.date_fin / etape2.nom_campagne / etape2.message)
        etape2 = {
            'date_debut':   periode.get('date_debut'),
            'date_fin':     periode.get('date_fin'),
            'nom_campagne': etape2_extra.get('nom_campagne', ''),
            'message':      etape2_extra.get('message', ''),
        }

        # ── Calcul de la durée en jours (inclusive) ──────────────────────
        duree_jours = None
        if etape2['date_debut'] and etape2['date_fin']:
            try:
                d_debut = date_type.fromisoformat(etape2['date_debut'])
                d_fin   = date_type.fromisoformat(etape2['date_fin'])
                duree_jours = (d_fin - d_debut).days + 1
            except (ValueError, TypeError):
                duree_jours = None

        return faces, supports, etape2, duree_jours

    def get(self, request):
        if not self._check_session(request):
            messages.warning(request, "Veuillez compléter les étapes précédentes.")
            return redirect('portail:reserver_etape1')

        faces, supports, etape2, duree_jours = self._get_recap(request)
        form = Etape3Form()
        return render(request, self.template_name, {
            'form':        form,
            'faces':       faces,
            'supports':    supports,
            'etape2':      etape2,
            'duree_jours': duree_jours,
        })

    def post(self, request):
        if not self._check_session(request):
            return redirect('portail:reserver_etape1')

        faces, supports, etape2, duree_jours = self._get_recap(request)
        form = Etape3Form(request.POST)

        if not form.is_valid():
            return render(request, self.template_name, {
                'form': form, 'faces': faces,
                'supports': supports, 'etape2': etape2,
                'duree_jours': duree_jours,
            })

        d = form.cleaned_data

        date_debut = date_type.fromisoformat(etape2['date_debut'])
        date_fin   = date_type.fromisoformat(etape2['date_fin'])

        # ── NOUVEAU : type_client / reference_client_saisie ─────────────────
        # DemandeReservation.save() se charge du rapprochement automatique
        # avec un Client existant si la référence saisie matche (voir le
        # modèle). Ici on transmet juste ce que le visiteur a rempli.
        demande = DemandeReservation.objects.create(
            nom_contact              = d['nom_contact'],
            societe                  = d.get('societe', ''),
            email                    = d['email'],
            telephone                = d['telephone'],
            accepte_contact          = True,  # Consentement automatique — plus d'option pour l'utilisateur
            type_client              = d.get('type_client', DemandeReservation.TYPE_CLIENT_NOUVEAU),
            reference_client_saisie  = d.get('reference_client_saisie', ''),
            date_debut_souhaitee     = date_debut,
            date_fin_souhaitee       = date_fin,
            nom_campagne             = etape2.get('nom_campagne', ''),
            message                  = etape2.get('message', ''),
            statut                   = DemandeReservation.STATUT_NOUVELLE,
        )
        if faces:
            demande.faces_souhaitees.set(faces)
        if supports:
            demande.supports_souhaites.set(supports)

        self._send_emails(demande, faces, supports, etape2)

        for key in ('demande_faces_uuids', 'demande_supports_uuids', 'demande_periode', 'demande_etape2'):
            request.session.pop(key, None)

        return redirect('portail:confirmation', uuid=demande.uuid)

    def _send_emails(self, demande, faces, supports, etape2):
        recap_emplacements = '\n'.join(
            [f"  - {f.support.code} · Face {f.label} · {f.support.quartier}" for f in faces] +
            [f"  - Écran {s.code} · {s.quartier}" for s in supports]
        ) or '  (aucun)'

        # ── NOUVEAU : mention du type de client dans l'email staff ──────────
        if demande.type_client == DemandeReservation.TYPE_CLIENT_EXISTANT:
            if demande.client_resolu_automatiquement:
                ligne_client = f"Client existant : rapproché automatiquement avec {demande.client.nom} ({demande.client.reference})"
            else:
                ligne_client = (
                    f"Client existant déclaré, référence saisie « {demande.reference_client_saisie or '—'} » "
                    f"— NON TROUVÉE, vérification manuelle nécessaire."
                )
        else:
            ligne_client = "Nouveau client"

        corps_staff = (
            f"Nouvelle demande reçue : {demande.reference}\n\n"
            f"Contact   : {demande.nom_contact} ({demande.societe or '—'})\n"
            f"Email     : {demande.email}\n"
            f"Téléphone : {demande.telephone}\n"
            f"{ligne_client}\n\n"
            f"Période   : {demande.date_debut_souhaitee:%d/%m/%Y} → {demande.date_fin_souhaitee:%d/%m/%Y}\n"
            f"Campagne  : {demande.nom_campagne or '—'}\n\n"
            f"Emplacements souhaités :\n{recap_emplacements}\n\n"
            f"Message :\n{demande.message or '—'}\n\n"
            f"Traiter : {getattr(settings, 'SITE_URL', '')}/staff/demandes/{demande.uuid}/"
        )
        try:
            send_mail(
                subject=f"[GeoAd] Nouvelle demande {demande.reference}",
                message=corps_staff,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[settings.CONTACT_EMAIL1, settings.CONTACT_EMAIL2],
                fail_silently=False,
            )
        except Exception as exc:
            logger.error("Email staff échoué pour demande %s : %s", demande.reference, exc)

        corps_visiteur = (
            f"Bonjour {demande.nom_contact},\n\n"
            f"Votre demande de réservation a bien été enregistrée.\n"
            f"Référence : {demande.reference}\n\n"
            f"Emplacements demandés :\n{recap_emplacements}\n\n"
            f"Période souhaitée : {demande.date_debut_souhaitee:%d/%m/%Y} → {demande.date_fin_souhaitee:%d/%m/%Y}\n\n"
            f"Notre équipe vous contactera à l'adresse {demande.email} "
            f"sous 24 heures ouvrables.\n\n"
            f"Cordialement,\nL'équipe Régie INTEGRAL"
        )
        try:
            send_mail(
                subject=f"Votre demande de réservation {demande.reference} — Régie INTEGRAL",
                message=corps_visiteur,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[demande.email],
                fail_silently=True,
            )
        except Exception as exc:
            logger.error("Email visiteur échoué : %s", exc)


class DemandePartageWizardBase(View):
    template_context = {'shared_request_mode': True}

    def get_draft(self, token):
        return get_object_or_404(
            DemandeReservation.objects.select_related('client').prefetch_related(
                'faces_souhaitees__support',
                'supports_souhaites',
            ),
            token_partage=token,
        )

    def session_key(self, token):
        return f'demande_partage_{token.hex}'

    def get_allowed_categories(self, demande):
        initial_formats = list(
            demande.faces_souhaitees.values_list(
                'support__format',
                flat=True,
            )
        )
        categories_initiales = dict(
            FormatSupport.objects.filter(
                code__in=[code for code in initial_formats if code]
            ).values_list('code', 'categorie')
        )
        return sorted({
            categories_initiales.get(code) or 'Autres'
            for code in initial_formats
        })

    def get_state(self, request, demande, token):
        key = self.session_key(token)
        state = request.session.get(key)
        allowed_categories = self.get_allowed_categories(demande)
        if state is None:
            state = {
                'faces': list(demande.faces_souhaitees.values_list('pk', flat=True)),
                'supports': list(demande.supports_souhaites.values_list('pk', flat=True)),
                'date_debut': demande.date_debut_souhaitee.isoformat(),
                'date_fin': demande.date_fin_souhaitee.isoformat(),
                'nom_campagne': demande.nom_campagne,
                'message': demande.message,
                'nom_contact': demande.nom_contact,
                'societe': demande.societe,
                'email': demande.email,
                'telephone': demande.telephone,
                'type_client': demande.type_client,
                'reference_client_saisie': (
                    demande.reference_client_saisie
                    or (demande.client.reference if demande.client else '')
                ),
                'client_name': demande.client.nom if demande.client else '',
                'allowed_categories': allowed_categories,
            }
            request.session[key] = state
        else:
            state['client_name'] = demande.client.nom if demande.client else ''
            state['allowed_categories'] = allowed_categories
        return state

    def get_selections(self, request, demande, token):
        state = self.get_state(request, demande, token)
        faces = list(
            FacePanneau.objects.filter(
                pk__in=state['faces'],
                support__actif=True,
            )
            .select_related('support')
        )
        supports = list(Support.objects.filter(pk__in=state['supports'], actif=True))
        return state, faces, supports

    def step_context(self, token, **context):
        context.update(self.template_context)
        context.update({
            'step1_url': reverse('portail:demande_partage', kwargs={'token': token}),
            'step2_url': reverse('portail:demande_partage_etape2', kwargs={'token': token}),
            'step3_url': reverse('portail:demande_partage_etape3', kwargs={'token': token}),
        })
        return context

    def redirect_if_submitted(self, demande):
        if demande.statut != DemandeReservation.STATUT_BROUILLON:
            return redirect('portail:confirmation', uuid=demande.uuid)
        return None


class DemandePartageEtape1View(DemandePartageWizardBase):
    """Le client peut modifier uniquement les faces demandées."""
    template_name = 'portail/reserver_etape1.html'

    def render_step(self, request, token, form, state, faces, demande):
        initial_selected_faces = [
            {
                'id': str(face.pk),
                'code': face.support.code,
                'label': face.get_label_display(),
                'quartier': face.support.quartier or face.support.ville,
                'support_id': str(face.support_id),
            }
            for face in faces
        ]
        return render(request, self.template_name, self.step_context(
            token,
            form=form,
            state=state,
            allowed_categories=state['allowed_categories'],
            initial_selected_faces=initial_selected_faces,
            panier=faces,
            filtres={
                'ville': request.GET.get('ville', '').strip(),
                'categorie': request.GET.get('categorie', '').strip(),
                'format': request.GET.get('format', '').strip(),
            },
            shared_edit_mode=True,
            availability_share_token=token,
            panneaux_confreres=demande.panneaux_confreres,
            nombre_faces_confreres=demande.nombre_faces_confreres,
        ))

    def get(self, request, token):
        demande = self.get_draft(token)
        response = self.redirect_if_submitted(demande)
        if response:
            return response
        state, faces, _ = self.get_selections(request, demande, token)
        state['supports'] = []
        request.session[self.session_key(token)] = state
        form = Etape1Form(initial={
            'faces_selectionnees': json.dumps(state['faces']),
            'supports_selectionnees': '[]',
            'date_debut': state['date_debut'],
            'date_fin': state['date_fin'],
        })
        return self.render_step(request, token, form, state, faces, demande)

    def post(self, request, token):
        demande = self.get_draft(token)
        response = self.redirect_if_submitted(demande)
        if response:
            return response
        state, faces, _ = self.get_selections(request, demande, token)
        state['supports'] = []
        request.session[self.session_key(token)] = state
        post_data = request.POST.copy()
        post_data['date_debut'] = state['date_debut']
        post_data['date_fin'] = state['date_fin']
        post_data['supports_selectionnees'] = '[]'
        form = Etape1Form(
            post_data,
            is_edit_mode=True,
            exclude_demande_id=demande.pk,
            has_external_panel=bool(demande.panneau_confrere),
        )
        if not form.is_valid():
            return self.render_step(request, token, form, state, faces, demande)

        data = form.cleaned_data
        selected_faces = FacePanneau.objects.filter(
            pk__in=data['faces_uuids'],
            support__actif=True,
        ).select_related('support')
        selected_formats = {
            face.support.format
            for face in selected_faces
        }
        selected_categories_by_format = dict(
            FormatSupport.objects.filter(
                code__in=[code for code in selected_formats if code]
            ).values_list('code', 'categorie')
        )
        selected_categories = {
            selected_categories_by_format.get(code) or 'Autres'
            for code in selected_formats
        }
        allowed_categories = set(self.get_allowed_categories(demande))

        if not selected_categories.issubset(allowed_categories):
            form.add_error(
                None,
                "Vous ne pouvez sélectionner que des faces de la catégorie "
                "initialement demandée.",
            )
            return self.render_step(request, token, form, state, faces, demande)

        state['allowed_categories'] = sorted(allowed_categories)

        state.update({
            'faces': data['faces_uuids'],
            'supports': [],
        })
        request.session[self.session_key(token)] = state
        return redirect('portail:demande_partage_etape2', token=token)


class DemandePartageEtape2View(DemandePartageWizardBase):
    """Le client vérifie les changements puis renvoie sa demande."""
    template_name = 'portail/demande_partage_recap.html'

    def build_context(self, request, demande, token):
        state, faces, supports = self.get_selections(request, demande, token)
        panneaux_confreres = demande.panneaux_confreres
        if (not faces and not supports and not panneaux_confreres) or not state.get('date_debut') or not state.get('date_fin'):
            return None
        days = (
            date.fromisoformat(state['date_fin'])
            - date.fromisoformat(state['date_debut'])
        ).days + 1
        return self.step_context(
            token,
            state=state,
            faces=faces,
            supports=supports,
            panneaux_confreres=panneaux_confreres,
            confreres_lignes=lignes_recap_confreres(panneaux_confreres),
            nombre_emplacements=len(faces) + len(supports) + demande.nombre_faces_confreres,
            periode={
                'date_debut': state['date_debut'],
                'date_fin': state['date_fin'],
            },
            duree_jours=days,
        )

    def get(self, request, token):
        demande = self.get_draft(token)
        response = self.redirect_if_submitted(demande)
        if response:
            return response
        context = self.build_context(request, demande, token)
        if context is None:
            messages.warning(request, "Veuillez d'abord compléter les coordonnées, les emplacements et les dates.")
            return redirect('portail:demande_partage', token=token)
        return render(request, self.template_name, context)

    def post(self, request, token):
        demande = self.get_draft(token)
        response = self.redirect_if_submitted(demande)
        if response:
            return response
        context = self.build_context(request, demande, token)
        if context is None:
            messages.warning(request, "Veuillez d'abord compléter les coordonnées, les emplacements et les dates.")
            return redirect('portail:demande_partage', token=token)
        state = self.get_state(request, demande, token)
        contact_form = Etape3Form(state)
        if not contact_form.is_valid():
            messages.error(request, "Les coordonnées ne sont plus valides. Veuillez revenir à l’étape 1.")
            return redirect('portail:demande_partage', token=token)

        data = contact_form.cleaned_data
        faces = context['faces']
        supports = context['supports']
        debut = date.fromisoformat(state['date_debut'])
        fin = date.fromisoformat(state['date_fin'])
        if any(not face.is_disponibles(debut, fin, exclude_demande_id=demande.pk) for face in faces):
            messages.error(
                request,
                "Un emplacement sélectionné n'est plus disponible sur cette période. "
                "Retournez à l'étape 1 pour modifier votre demande.",
            )
            return redirect('portail:demande_partage', token=token)

        try:
            with transaction.atomic():
                demande = (
                    DemandeReservation.objects
                    .select_for_update()
                    .get(pk=demande.pk, statut=DemandeReservation.STATUT_BROUILLON)
                )
                verifier_disponibilite_confreres(demande.panneaux_confreres, debut, fin, demande_id=demande.pk)
                reference = data.get('reference_client_saisie', '').strip()
                client = None
                if data['type_client'] == DemandeReservation.TYPE_CLIENT_EXISTANT:
                    client = Client.objects.filter(
                        reference__iexact=reference,
                        type_entite=Client.TYPE_CLIENT,
                    ).first()

                demande.type_client = data['type_client']
                demande.reference_client_saisie = reference
                demande.client = client
                demande.nom_contact = data['nom_contact']
                demande.societe = data.get('societe') or (client.nom if client else '') or (demande.agence.nom if demande.agence else '')
                demande.email = data['email']
                demande.telephone = data['telephone']
                demande.accepte_contact = data['accepte_contact']
                demande.date_debut_souhaitee = debut
                demande.date_fin_souhaitee = fin
                demande.nom_campagne = state['nom_campagne']
                demande.message = state['message']
                demande.statut = DemandeReservation.STATUT_NOUVELLE
                demande.full_clean(exclude=['reference'])
                demande.save()
                demande.faces_souhaitees.set(faces)
                demande.supports_souhaites.set(supports)
                from campaigns.exploitation_models import EvenementExploitation

                EvenementExploitation.objects.create(
                    exploitation=demande.exploitation,
                    description=f'Demande complétée par le client · {demande.nom_contact}',
                )
        except DemandeReservation.DoesNotExist:
            return redirect('portail:confirmation', uuid=demande.uuid)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return redirect('portail:demande_partage', token=token)

        request.session.pop(self.session_key(token), None)
        return redirect('portail:confirmation', uuid=demande.uuid)


class DemandePartageEtape3View(DemandePartageWizardBase):
    """Ancienne URL conservée pour rediriger vers le récapitulatif en deux étapes."""

    def get(self, request, token):
        return redirect('portail:demande_partage_etape2', token=token)

    def post(self, request, token):
        return redirect('portail:demande_partage_etape2', token=token)


class ConfirmationView(View):
    """
    Affiche le récapitulatif d'une demande de réservation.

    Utilisée à deux moments :
      1. Juste après la soumission → redirection directe avec l'uuid.
      2. Plus tard, via le lien reçu par email ou via la page de suivi
         (recherche par référence + email), pour connaître le statut de
         traitement (nouvelle / en cours / validée / refusée).
    """
    template_name = 'portail/confirmation.html'

    def get(self, request, uuid):
        demande = get_object_or_404(
            DemandeReservation.objects.select_related('campagne'),
            uuid=uuid,
        )
        return render(request, self.template_name, {
            'demande': demande,
            'hide_portal_navigation': True,
        })


class SuiviDemandeView(View):
    """
    Page de recherche : un visiteur retrouve sa demande à partir de sa
    référence + email, puis est redirigé vers ConfirmationView qui affiche
    le statut détaillé.
    """
    template_name = 'portail/suivi_demande.html'

    def get(self, request):
        form = SuiviDemandeForm()
        return render(request, self.template_name, {'form': form})

    def post(self, request):
        form = SuiviDemandeForm(request.POST)
        if form.is_valid():
            demande = form.cleaned_data['demande']
            return redirect('portail:confirmation', uuid=demande.uuid)
        return render(request, self.template_name, {'form': form})
# ══════════════════════════════════════════════════════════════════════════════
# API JSON
# ══════════════════════════════════════════════════════════════════════════════

class ApiGeoJsonView(View):
    """
    Retourne un GeoJSON de tous les supports actifs pour Leaflet.
    Mise en cache 5 minutes.
    """

    def get(self, request):
        cached = cache.get(GEOJSON_CACHE_KEY)
        if cached:
            return JsonResponse(cached, safe=False)

        today = timezone.now()

        supports = (
            Support.objects
            .filter(actif=True)
            .select_related('ecran_info')
            .prefetch_related(
                Prefetch(
                    'faces',
                    queryset=FacePanneau.objects.prefetch_related(
                        'lignes_campagne__campagne',
                        'lignes_reservation__reservation',
                    )
                )
            )
        )

        features = []
        for support in supports:
            if support.type_support == 'panneau':
                faces_data = []
                for face in support.faces.all():
                    statut = face.get_statut(date_debut=today, date_fin=today)
                    faces_data.append({
                        'uuid':   str(face.uuid) if hasattr(face, 'uuid') else str(face.pk),
                        'label':  face.label,
                        'statut': statut,
                    })
                color = _color_for_support(support, faces_data)
            else:
                faces_data = []
                color = '#3b82f6'

            features.append({
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [float(support.longitude), float(support.latitude)],
                },
                'properties': {
                    'uuid':         str(support.uuid),
                    'code':         support.code,
                    'nom':          support.nom,
                    'type_support': support.type_support,
                    'format':       support.format,
                    'ville':        support.ville,
                    'quartier':     support.quartier,
                    'adresse':      support.adresse,
                    'color':        color,
                    'faces':        faces_data,
                    'detail_url':   f"/gestion/portail/support/{support.uuid}/",
                },
            })

        geojson = {'type': 'FeatureCollection', 'features': features}
        cache.set(GEOJSON_CACHE_KEY, geojson, GEOJSON_CACHE_TIMEOUT)
        return JsonResponse(geojson, safe=False)


class ApiCheckDispoView(View):
    """
    Vérifie la disponibilité d'une liste de faces sur une période.
    Body JSON : { "faces": ["uuid1","uuid2"], "date_debut":"YYYY-MM-DD", "date_fin":"YYYY-MM-DD" }
    """

    def post(self, request):
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'JSON invalide'}, status=400)

        faces_uuids = body.get('faces', [])
        date_debut_str = body.get('date_debut', '')
        date_fin_str   = body.get('date_fin', '')

        if not faces_uuids or not date_debut_str or not date_fin_str:
            return JsonResponse({'error': 'Paramètres manquants'}, status=400)

        try:
            from datetime import date as date_type
            date_debut = date_type.fromisoformat(date_debut_str)
            date_fin   = date_type.fromisoformat(date_fin_str)
        except ValueError:
            return JsonResponse({'error': 'Format de date invalide (YYYY-MM-DD)'}, status=400)

        if date_fin <= date_debut:
            return JsonResponse({'error': 'date_fin doit être > date_debut'}, status=400)

        faces = (
            FacePanneau.objects.filter(
                uuid__in=faces_uuids,
                support__actif=True,
            )
            .select_related('support')
            .prefetch_related(
                Prefetch(
                    'lignes_campagne',
                    queryset=LigneCampagne.objects.filter(
                        campagne__date_debut__lte=date_fin,
                        campagne__date_fin__gte=date_debut,
                        campagne__statut__in=['en_cours', 'a_venir'],
                    ).select_related('campagne'),
                ),
                Prefetch(
                    'lignes_reservation',
                    queryset=ReservationLigne.objects.filter(
                        reservation__date_debut__lte=timezone.make_aware(
                            timezone.datetime.combine(date_fin, timezone.datetime.max.time())
                        ),
                        reservation__date_fin__gte=timezone.make_aware(
                            timezone.datetime.combine(date_debut, timezone.datetime.min.time())
                        ),
                        reservation__statut__in=[STATUT_EN_ATTENTE, STATUT_CONFIRMEE],
                    ).select_related('reservation'),
                ),
            )
        )

        resultats = []
        for face in faces:
            periodes_occupees = []

            for lc in face.lignes_campagne.all():
                periodes_occupees.append({
                    'debut': str(lc.campagne.date_debut),
                    'fin':   str(lc.campagne.date_fin),
                    'type':  'campagne',
                    'label': lc.campagne.nom,
                })

            for rl in face.lignes_reservation.all():
                periodes_occupees.append({
                    'debut': str(rl.reservation.date_debut.date()),
                    'fin':   str(rl.reservation.date_fin.date()),
                    'type':  'reservation',
                    'label': rl.reservation.nom,
                })

            resultats.append({
                'face_uuid':       str(face.uuid) if hasattr(face, 'uuid') else str(face.pk),
                'face_label':      face.label,
                'support_code':    face.support.code,
                'disponible':      len(periodes_occupees) == 0,
                'periodes_occupees': periodes_occupees,
            })

        return JsonResponse({'resultats': resultats})
