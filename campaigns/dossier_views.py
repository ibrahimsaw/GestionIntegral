import logging
import os
from base64 import b64encode
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path

from django.contrib import messages
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Prefetch, Q, prefetch_related_objects
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from accounts.decorators import staff_required
from inventory.confrere_catalogue import statut_validation_confreres
from inventory.models import FormatSupport
from PIL import Image, ImageOps
from piges.drive_piges import DrivePigesError, download_photo, get_drive_service
from piges.models import PigeFichier

from .dossier_forms import (
    BonClientDossierForm, CommandeForm, FactureForm, LignesCommandeFormSet, PigePoseForm, PoseForm,
    PrestataireForm, RemisePigesForm, SuiviCommandeForm,
    TarifPrestataireForm, affiches_posables, affiches_pretes, choix_affiches,
    faces_confreres_de_la_campagne, faces_de_la_campagne,
)
from .dossier_progression import ETAPES, avec_progression, campagnes_avec_progression, parcours_campagne, parcours_dossier, progression
from .dossier_models import (
    CommandeDossier, Dossier, EvenementDossier, FacturePrestataire, LigneCommandeDossier,
    NaturePrestation, PoseDossier, Prestataire, TarifPrestataire,
)
from .models import Campagne, PreuveDiffusion, Reservation
from .tarification import lignes_impression

logger = logging.getLogger(__name__)


def dossiers():
    return Dossier.objects.defer('fichier_bc_client').select_related(
        'client', 'responsable', 'demande__client', 'demande__traite_par',
    )


def enregistrer_evenement(dossier, utilisateur, description):
    EvenementDossier.objects.create(dossier=dossier, auteur=utilisateur, description=description[:400])
    Dossier.objects.filter(pk=dossier.pk).update(modifie_le=timezone.now())


def enregistrer_evenement_campagne(campagne, utilisateur, description):
    EvenementDossier.objects.create(campagne=campagne, auteur=utilisateur, description=description[:400])


def associer_campagne_dossier(campagne, demande, reservation, utilisateur):
    dossier = demande.dossier if demande else (reservation.dossier if reservation else None)
    if dossier and Campagne.objects.filter(pk=campagne.pk, dossier__isnull=True).update(dossier=dossier):
        campagne.dossier = dossier
        enregistrer_evenement(dossier, utilisateur, f'Campagne rattachée · {campagne.nom}')


def afficher_formulaire(request, titre, retour, form, **contexte):
    for element in [form, *contexte.get('formset', [])]:
        styliser_formulaire(element)
    return render(request, 'campaigns/dossier_form.html', {
        'titre': titre, 'retour': retour, 'form': form, **contexte,
    })


def styliser_formulaire(form):
    from django import forms

    for field in form.fields.values():
        widget = field.widget
        if not widget.is_hidden:
            widget.attrs['class'] = (
                'form-check-input' if isinstance(widget, forms.CheckboxInput)
                else 'form-select' if isinstance(widget, forms.Select)
                else 'form-control'
            )


def fichier_prive(contenu, nom):
    if not contenu:
        raise Http404
    response = FileResponse(BytesIO(contenu), as_attachment=True, filename=nom)
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@staff_required
def liste(request):
    elements = avec_progression(dossiers())
    recherche = request.GET.get('q', '').strip()
    etape = request.GET.get('etape', '')
    if recherche:
        filtre = (
            Q(titre__icontains=recherche) | Q(client__nom__icontains=recherche)
            | Q(demande__nom_campagne__icontains=recherche) | Q(demande__reference__icontains=recherche)
            | Q(demande__societe__icontains=recherche) | Q(demande__client__nom__icontains=recherche)
        )
        numero = recherche.upper().removeprefix('DOS-')
        if numero.isdecimal() and len(numero) <= 18:
            filtre |= Q(pk=int(numero))
        elements = elements.filter(filtre)
    compteurs = dict(elements.order_by().values_list('etape').annotate(total=Count('pk')))
    if etape in ETAPES:
        elements = elements.filter(etape=etape)
    page = Paginator(elements, 20).get_page(request.GET.get('page'))
    return render(request, 'campaigns/dossier_list.html', {
        'dossiers': [(dossier, progression(dossier)) for dossier in page],
        'page': page, 'recherche': recherche, 'etape': etape,
        'etapes': [(code, libelle, compteurs.get(code, 0)) for code, libelle in ETAPES.items()],
        'total_dossiers': sum(compteurs.values()),
    })


@staff_required
@require_http_methods(['GET', 'POST'])
def detail(request, pk):
    dossier = get_object_or_404(avec_progression(dossiers()), pk=pk)
    bon_client_form = BonClientDossierForm(request.POST or None, request.FILES or None, instance=dossier)
    if request.method == 'POST' and bon_client_form.is_valid():
        with transaction.atomic():
            dossier = bon_client_form.save()
            enregistrer_evenement(dossier, request.user, 'Bon de commande client mis à jour')
        messages.success(request, 'Bon de commande client enregistré.')
        return redirect('dossier_detail', pk=pk)
    if bon_client_form.is_bound:
        dossier = get_object_or_404(avec_progression(dossiers()), pk=pk)
    demande = dossier.demande
    prefetch_related_objects(dossier.reservations.all(), 'client', 'created_by', 'contrat', 'lignes__support', 'lignes__face')
    peut_traiter_demande = (
        demande.peut_etre_traitee
        and not demande.supports_souhaites.exists()
        and (demande.faces_souhaitees.exists() or bool(demande.panneaux_confreres))
        and statut_validation_confreres(demande) in ('', 'confirme')
    )
    suivi = progression(dossier)
    if peut_traiter_demande and dossier.etape == 'demande':
        suivi['action'] = 'Créer une campagne'
        suivi['lien'] = f"{reverse('campagne_create')}?demande={demande.uuid}"
    return render(request, 'campaigns/dossier_detail.html', {
        'dossier': dossier,
        'bon_client_form': bon_client_form,
        'progression': suivi,
        'jalons': parcours_dossier(dossier, suivi),
        'peut_traiter_demande': peut_traiter_demande,
        'historique': dossier.historique.select_related('auteur')[:50],
    })


@staff_required
def dossier_lie(request, source, pk):
    modele = {'reservation': Reservation, 'campagne': Campagne}.get(source)
    if modele is None:
        raise Http404
    objet = get_object_or_404(modele.objects.only('dossier_id'), pk=pk, dossier__isnull=False)
    return redirect('dossier_detail', pk=objet.dossier_id)


@staff_required
@require_http_methods(['GET', 'POST'])
def suivi_campagne(request, pk):
    campagne = get_object_or_404(campagnes_avec_progression(Campagne.objects.select_related('dossier')), pk=pk)
    remise_form = RemisePigesForm(request.POST or None, instance=campagne)
    styliser_formulaire(remise_form)
    if request.method == 'POST' and remise_form.is_valid():
        with transaction.atomic():
            campagne = remise_form.save()
            enregistrer_evenement_campagne(campagne, request.user, 'Dates de suivi mises à jour')
        messages.success(request, 'Dates de suivi enregistrées.')
        return redirect('campagne_suivi', pk=pk)
    commandes = campagne.commandes_prestataires.defer('pdf').select_related('prestataire').prefetch_related(
        'lignes', Prefetch('factures', queryset=FacturePrestataire.objects.defer('fichier')),
    )
    bilan_pose = campagne.poses.exclude(etat=PoseDossier.Etat.ANNULEE).aggregate(
        attendues=Count('pk'),
        posees=Count('pk', filter=Q(etat=PoseDossier.Etat.POSEE)),
        piges_valides=Count('pk', filter=Q(pige=PoseDossier.Pige.VALIDEE)),
    )
    parcours = parcours_campagne(campagne)
    return render(request, 'campaigns/campagne_suivi.html', {
        'campagne': campagne,
        'affiches_pretes': affiches_pretes(campagne),
        'a_des_affiches': choix_affiches(campagne).exists(),
        'parcours': parcours,
        'lien_parcours': parcours['ancre'] or reverse(
            'campagne_edit' if campagne.statut == Campagne.STATUT_BROUILLON else 'campagne_detail', args=[pk],
        ),
        'remise_form': remise_form,
        'commandes': commandes,
        'poses': campagne.poses.select_related('face', 'visuel', 'commande__prestataire').defer('photo_pige', 'commande__pdf').prefetch_related('photos_drive'),
        'preuves': PreuveDiffusion.objects.filter(campagne=campagne).select_related('ligne', 'ligne__face', 'ligne__support'),
        'piges_drive': PigeFichier.objects.filter(campagne=campagne, pose__isnull=True).select_related('ligne'),
        'peut_importer_faces': faces_de_la_campagne(campagne).exists() or bool(next(faces_confreres_de_la_campagne(campagne), None)),
        'bilan_pose': bilan_pose,
        'historique': campagne.historique_prestations.select_related('auteur')[:50],
    })


@staff_required
def bc_client(request, pk):
    dossier = get_object_or_404(Dossier.objects.only('fichier_bc_client', 'nom_bc_client'), pk=pk)
    return fichier_prive(dossier.fichier_bc_client, dossier.nom_bc_client)


@staff_required
def prestataires(request, pk=None):
    prestataire = get_object_or_404(Prestataire, pk=pk) if pk else None
    if prestataire:
        return render(request, 'campaigns/dossier_prestataires.html', {
            'prestataire': prestataire, 'tarifs': prestataire.tarifs.select_related('format_support'),
        })
    recherche = request.GET.get('q', '').strip()
    elements = Prestataire.objects.all()
    if recherche:
        elements = elements.filter(
            Q(nom__icontains=recherche) | Q(contact__icontains=recherche) | Q(telephone__icontains=recherche)
        )
    page = Paginator(elements, 20).get_page(request.GET.get('page'))
    return render(request, 'campaigns/dossier_prestataires.html', {'page': page, 'recherche': recherche})


@staff_required
@require_http_methods(['GET', 'POST'])
def prestataire_modifier(request, pk=None):
    prestataire = get_object_or_404(Prestataire, pk=pk) if pk else None
    form = PrestataireForm(request.POST or None, instance=prestataire)
    if request.method == 'POST' and form.is_valid():
        return redirect('dossier_prestataire_detail', pk=form.save().pk)
    retour = reverse('dossier_prestataire_detail', args=[pk]) if pk else reverse('dossier_prestataires')
    return afficher_formulaire(
        request,
        'Modifier le prestataire' if pk else 'Nouveau prestataire',
        retour,
        form,
        variant='prestataire',
        prestataire=prestataire,
    )


@staff_required
@require_http_methods(['GET', 'POST'])
def tarif_modifier(request, pk, tarif_pk=None):
    prestataire = get_object_or_404(Prestataire, pk=pk)
    tarif = get_object_or_404(prestataire.tarifs, pk=tarif_pk) if tarif_pk else TarifPrestataire(prestataire=prestataire)
    form = TarifPrestataireForm(request.POST or None, instance=tarif)
    if request.method == 'POST' and form.is_valid():
        form.save()
        return redirect('dossier_prestataire_detail', pk=pk)
    return afficher_formulaire(
        request,
        f'Tarif · {prestataire}',
        reverse('dossier_prestataire_detail', args=[pk]),
        form,
        variant='tarif',
        prestataire=prestataire,
        tarif=tarif if tarif_pk else None,
    )


@staff_required
@require_http_methods(['GET', 'POST'])
def commande_creer(request, pk, commande_pk=None):
    campagne = get_object_or_404(Campagne, pk=pk)
    commande = obtenir_commande(pk, commande_pk) if commande_pk else None
    if commande and commande.emis_le:
        return redirect('dossier_commande_detail', pk=pk, commande_pk=commande.pk)
    nature = commande.nature if commande else request.GET.get('nature') or request.POST.get('nature') or NaturePrestation.IMPRESSION
    if nature not in NaturePrestation.values:
        raise Http404
    prestataire_pk = request.GET.get('prestataire', '')
    prestataire_initial = Prestataire.objects.filter(pk=int(prestataire_pk)).first() if (
        prestataire_pk.isascii() and prestataire_pk.isdecimal() and len(prestataire_pk) <= 18
    ) else None
    initial_commande = {}
    if not commande:
        initial_commande['prevu_le'] = campagne.date_debut
        if prestataire_initial:
            initial_commande['prestataire'] = prestataire_initial
    form = CommandeForm(
        request.POST or None, instance=commande, campagne=campagne, nature=nature,
        initial=initial_commande or None,
    )
    tarifs = TarifPrestataire.objects.filter(actif=True, nature=nature).select_related('format_support', 'prestataire')
    lignes_existantes = list(commande.lignes.select_related('tarif', 'format_support').all()) if commande else []
    initial = [
        {'tarif': ligne.tarif_id, 'quantite': ligne.quantite, 'complement': ligne.complement,
         'visuel': ligne.visuel_id, 'format_support': ligne.format_support_id, 'surface_unitaire': ligne.surface_unitaire,
         'ville': ligne.ville,
         'type_impression': ligne.type_impression or ligne.tarif.type_impression,
         'type_display': ligne.get_type_impression_display(),
         'format_id': ligne.format_support_id,
         'format_display': ligne.format_libelle or (
             ligne.format_support.dimensions or ligne.format_support.code if ligne.format_support_id else ''
         ),
         'lieux_display': ligne.lieux,
         'lieux': ligne.lieux,
         'villes': [ligne.ville] if ligne.ville else [],
         'poses': list(ligne.poses_tarifees.values_list('pk', flat=True)),
         'prix_exceptionnel': ligne.prix_unitaire if ligne.motif_prix else None, 'motif_prix': ligne.motif_prix}
        for ligne in lignes_existantes
    ]
    besoins = besoins_impression(campagne) if nature == NaturePrestation.IMPRESSION else []
    if not commande and nature == NaturePrestation.IMPRESSION:
        for besoin in besoins[:40]:
            candidats = [
                tarif for tarif in tarifs if tarif.prestataire_id == prestataire_initial.pk
                and tarif.type_impression == besoin['type'] and tarif.format_support_id in (None, besoin['format_id'])
                and (not tarif.ville or tarif.ville.casefold() in besoin['villes_casefold'])
            ] if prestataire_initial else []
            if len(besoin['villes']) > 1:
                generiques = [tarif for tarif in candidats if not tarif.ville]
                candidats = generiques or (candidats if len(candidats) == 1 else [])
            candidats.sort(key=lambda tarif: (bool(tarif.format_support_id), bool(tarif.ville)), reverse=True)
            initial.append({
                'tarif': candidats[0].pk if candidats else None,
                'quantite': besoin['quantite'],
                'format_support': besoin['format_id'],
                'ville': besoin['ville'],
                'surface_unitaire': besoin['surface'],
                'type_impression': besoin['type'],
                'type_display': besoin['label'],
                'format_id': besoin['format_id'],
                'format_display': besoin['format'],
                'lieux_display': besoin['lieux_display'],
                'lieux': besoin['lieux_display'],
                'villes': besoin['villes'],
            })
    formset = LignesCommandeFormSet(
        request.POST or None, initial=initial,
        form_kwargs={'tarifs': tarifs, 'campagne': campagne, 'nature': nature, 'commande': commande}, prefix='lignes',
    )
    if request.method == 'POST' and all([form.is_valid(), formset.is_valid()]):
        lignes = [
            ligne.cleaned_data for ligne in formset
            if ligne.cleaned_data and not ligne.cleaned_data.get('DELETE')
        ]
        prestataire = form.cleaned_data['prestataire']
        poses = [pose.pk for ligne in lignes for pose in ligne.get('poses', ())]
        if any(ligne['tarif'].prestataire_id != prestataire.pk or ligne['tarif'].nature != form.cleaned_data['nature'] for ligne in lignes):
            form.add_error(None, 'Chaque tarif doit correspondre au prestataire et au type de commande choisis.')
        elif len(poses) != len(set(poses)):
            form.add_error(None, 'Chaque face doit figurer une seule fois sur le bon de pose.')
        else:
            with transaction.atomic():
                if commande_pk and not CommandeDossier.objects.filter(pk=commande_pk, emis_le__isnull=True).update(
                    nature=form.cleaned_data['nature'], prestataire=prestataire,
                    prevu_le=form.cleaned_data['prevu_le'], instructions=form.cleaned_data['instructions'],
                    lieu_livraison=form.cleaned_data.get(
                        'lieu_livraison', commande.lieu_livraison if commande else '',
                    ),
                ):
                    return redirect('dossier_commande_detail', pk=pk, commande_pk=commande_pk)
                commande = form.save(commit=False)
                if commande_pk:
                    commande.lignes.all().delete()
                else:
                    commande.campagne = campagne
                    commande.save()
                campagne.poses.filter(commande=commande).exclude(pk__in=poses).update(commande=None, ligne_commande=None)
                rattachees = campagne.poses.filter(
                    Q(commande__isnull=True) | Q(commande=commande), pk__in=poses,
                ).update(commande=commande)
                if rattachees != len(poses):
                    transaction.set_rollback(True)
                    messages.error(request, 'Une pose sélectionnée est déjà rattachée à un autre bon.')
                    return redirect(request.path)
                for ligne in lignes:
                    tarif = ligne['tarif']
                    visuel = ligne.get('visuel')
                    format_support = ligne.get('format_support') or tarif.format_support
                    prix = ligne['prix_exceptionnel']
                    ligne_commande = LigneCommandeDossier.objects.create(
                        commande=commande, tarif=tarif, description=tarif.libelle, unite=tarif.unite,
                        quantite=ligne['quantite'], prix_unitaire=tarif.prix_unitaire if prix is None else prix,
                        complement=ligne['complement'], lieux=ligne.get('lieux', ''), motif_prix=ligne['motif_prix'],
                        visuel=visuel, affiche_libelle=(
                            f'{visuel.nom_affiche} · {visuel.fichier.name.rsplit("/", 1)[-1]}' if visuel else ''
                        )[:300],
                        format_support=format_support,
                        format_libelle=(format_support.dimensions or format_support.code) if format_support else '',
                        type_impression=tarif.type_impression, surface_unitaire=ligne.get('surface_unitaire'),
                        ville=ligne.get('ville') or tarif.ville,
                    )
                    if ligne.get('poses'):
                        campagne.poses.filter(
                            pk__in=[pose.pk for pose in ligne['poses']], commande=commande,
                        ).update(ligne_commande=ligne_commande)
                action = 'modifié' if commande_pk else 'créé'
                enregistrer_evenement_campagne(campagne, request.user, f'{commande.reference} · Brouillon {commande.get_nature_display()} {action}')
            messages.success(request, 'Brouillon du bon de commande enregistré.')
            return redirect('dossier_commande_detail', pk=pk, commande_pk=commande.pk)
    return afficher_formulaire(
        request, 'Modifier le brouillon' if commande_pk else 'Nouveau bon de commande',
        reverse('dossier_commande_detail', args=[pk, commande_pk]) if commande_pk else reverse('campagne_suivi', args=[pk]), form,
        campagne=campagne, formset=formset, besoins=besoins, variant='commande',
        choix_prestataire=not commande and nature == NaturePrestation.IMPRESSION and bool(besoins),
        prestataire_selectionne=bool(form['prestataire'].value()),
        surfaces_formats=dict(FormatSupport.objects.values_list('pk', 'superficie')) if nature == NaturePrestation.IMPRESSION else {},
        nature=nature, tarifs_data={
            tarif.pk: {'prestataire': tarif.prestataire_id, 'nature': tarif.nature, 'prix': str(tarif.prix_unitaire),
                       'format': tarif.format_support_id, 'surface': tarif.format_support.superficie if tarif.format_support_id else None,
                       'unite': tarif.unite, 'type': tarif.type_impression, 'ville': tarif.ville}
            for tarif in tarifs
        },
    )


def besoins_impression(campagne):
    formats = list(FormatSupport.objects.all())
    par_code = {format_support.code: format_support for format_support in formats}
    par_dimensions = {format_support.dimensions: format_support for format_support in formats}
    groupes = {
        (ville, f'parc:{code}', code): par_code.get(code)
        for ville, code in campagne.lignes.filter(face__isnull=False).values_list('face__support__ville', 'face__support__format')
    }
    groupes.update({
        (panneau.get('ville'), f"confrere:{panneau['format']}", panneau['format']): par_dimensions.get(panneau['format'])
        for panneau in campagne.panneaux_confreres
    })
    faces_par_groupe = {}
    for ligne in (
        campagne.lignes.filter(face__isnull=False)
        .values('face__support__ville', 'face__support__format')
        .annotate(nombre=Count('face_id', distinct=True))
    ):
        ville = ligne['face__support__ville']
        code = ligne['face__support__format']
        faces_par_groupe[(ville, f'parc:{code}', code)] = ligne['nombre']
    for panneau in campagne.panneaux_confreres:
        cle = (panneau.get('ville'), f"confrere:{panneau['format']}", panneau['format'])
        faces_par_groupe[cle] = faces_par_groupe.get(cle, 0) + panneau.get('nombre_faces', 0)
    lieux_par_groupe = {}
    lignes = campagne.lignes.filter(face__isnull=False).select_related('face__support').order_by(
        'face__support__nom', 'face__support__code', 'face__label',
    )
    for ligne in lignes:
        support = ligne.face.support
        cle = (support.ville, f'parc:{support.format}', support.format)
        lieux = lieux_par_groupe.setdefault(cle, {})
        lieu = lieux.setdefault(support.pk, {'nom': support.nom or support.code, 'code': support.code, 'faces': set()})
        lieu['faces'].add(ligne.face.label)
    for panneau in campagne.panneaux_confreres:
        cle = (panneau.get('ville'), f"confrere:{panneau['format']}", panneau['format'])
        nom = panneau.get('nom') or panneau.get('emplacement') or 'Emplacement confrère'
        lieu = panneau.get('emplacement')
        libelle = f'{nom} · {lieu}' if lieu and lieu != nom else nom
        lieux_par_groupe.setdefault(cle, {}).setdefault(libelle, {'libelle': libelle})

    besoins = {}
    for (ville, code, nom), format_support in groupes.items():
        format_libelle = format_support.dimensions or format_support.code if format_support else nom
        lieux = []
        for lieu in lieux_par_groupe.get((ville, code, nom), {}).values():
            if 'faces' in lieu:
                faces = ', '.join(sorted(lieu['faces']))
                suffixe = f' · face{"s" if len(lieu["faces"]) > 1 else ""} {faces}'
                libelle = f'{lieu["nom"]} · {lieu["code"]}{suffixe}'
            else:
                libelle = lieu['libelle']
            lieux.append(libelle)
        for article in lignes_impression(campagne.frais_faces_par_format, ville, code):
            cle = (article['type'], format_support.pk if format_support else None, format_libelle)
            besoin = besoins.setdefault(cle, {
                **article,
                'format': format_libelle,
                'format_id': format_support.pk if format_support else None,
                'surface': format_support.superficie if format_support else None,
                'quantite': 0,
                'nombre_faces': 0,
                'villes': set(),
                'lieux': set(),
            })
            besoin['quantite'] += article['quantite']
            besoin['nombre_faces'] += faces_par_groupe.get((ville, code, nom), 0)
            if ville:
                besoin['villes'].add(ville)
            besoin['lieux'].update(lieux)

    resultat = []
    for besoin in besoins.values():
        besoin['villes'] = sorted(besoin['villes'])
        besoin['villes_casefold'] = {ville.casefold() for ville in besoin['villes']}
        besoin['ville'] = besoin['villes'][0] if len(besoin['villes']) == 1 else ''
        besoin['lieux'] = sorted(besoin['lieux'])
        besoin['lieux_display'] = '\n'.join(besoin['lieux'])
        resultat.append(besoin)
    return sorted(resultat, key=lambda besoin: (besoin['label'], besoin['format'].casefold()))


def obtenir_commande(pk, commande_pk):
    return get_object_or_404(
        CommandeDossier.objects.defer('pdf').select_related('campagne', 'prestataire').prefetch_related(
            'lignes__visuel', 'lignes__poses_tarifees__visuel', Prefetch('factures', queryset=FacturePrestataire.objects.defer('fichier')),
        ),
        pk=commande_pk, campagne_id=pk,
    )


@staff_required
def commande_detail(request, pk, commande_pk):
    commande = obtenir_commande(pk, commande_pk)
    return render(request, 'campaigns/dossier_commande.html', {
        'commande': commande, 'factures': commande.factures.all(),
    })


@staff_required
@require_POST
def commande_emettre(request, pk, commande_pk):
    with transaction.atomic():
        commande = get_object_or_404(
            CommandeDossier.objects.select_for_update().defer('pdf').select_related('campagne', 'prestataire'),
            campagne_id=pk, pk=commande_pk,
        )
        if not commande.emis_le:
            commande.emis_le = timezone.now()
            logo = finders.find('img/Logo-Integral-2-768x768.png')
            html = render_to_string('campaigns/dossier_commande_pdf.html', {
                'commande': commande,
                'poses': commande.posedossier_set.filter(ligne_commande__isnull=True).only('emplacement', 'date_prevue'),
                'design': settings.DESIGN_CONFIG,
                'logo': b64encode(Path(logo).read_bytes()).decode('ascii') if logo else '',
                'contact_tel': settings.CONTACT_TEL1,
                'contact_email': settings.CONTACT_EMAIL1,
            })
            try:
                with ExitStack() as ressources:
                    dossier_dll = Path(r'C:\msys64\ucrt64\bin')
                    if hasattr(os, 'add_dll_directory') and dossier_dll.is_dir():
                        ressources.enter_context(os.add_dll_directory(dossier_dll))
                    from weasyprint import HTML

                    pdf = HTML(string=html).write_pdf()
            except (ImportError, OSError):
                logger.exception('Impossible de générer le PDF du bon %s', commande.reference)
                messages.error(request, 'La génération du PDF est indisponible. Le bon reste en brouillon.')
            else:
                modifiee = CommandeDossier.objects.filter(pk=commande.pk, emis_le__isnull=True).update(
                    emis_le=commande.emis_le, pdf=pdf,
                )
                if modifiee:
                    enregistrer_evenement_campagne(commande.campagne, request.user, f'{commande.reference} · Bon de commande émis')
                    messages.success(request, 'Bon de commande émis. Le PDF est disponible.')
    return redirect('dossier_commande_detail', pk=pk, commande_pk=commande_pk)


@staff_required
def commande_pdf(request, pk, commande_pk):
    commande = get_object_or_404(CommandeDossier.objects.only('pdf'), campagne_id=pk, pk=commande_pk)
    return fichier_prive(commande.pdf, f'{commande.reference}.pdf')


@staff_required
@require_http_methods(['GET', 'POST'])
def commande_suivi(request, pk, commande_pk):
    commande = obtenir_commande(pk, commande_pk)
    if not commande.emis_le:
        raise Http404
    form = SuiviCommandeForm(request.POST or None, instance=commande)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            form.save()
            for ligne in commande.lignes.all():
                quantite = form.cleaned_data[f'realisee_{ligne.pk}']
                if ligne.quantite_realisee != quantite:
                    ligne.quantite_realisee = quantite
                    ligne.save(update_fields=['quantite_realisee'])
            enregistrer_evenement_campagne(commande.campagne, request.user, f'{commande.reference} · Suivi de la prestation mis à jour')
        return redirect('dossier_commande_detail', pk=pk, commande_pk=commande_pk)
    return afficher_formulaire(
        request, f'Suivi · {commande.reference}', reverse('dossier_commande_detail', args=[pk, commande_pk]), form,
        campagne=commande.campagne, variant='suivi',
    )


@staff_required
@require_http_methods(['GET', 'POST'])
def facture_modifier(request, pk, commande_pk, facture_pk=None):
    commande = obtenir_commande(pk, commande_pk)
    if not commande.emis_le:
        raise Http404
    facture = (
        get_object_or_404(commande.factures.defer('fichier'), pk=facture_pk)
        if facture_pk else FacturePrestataire(commande=commande)
    )
    form = FactureForm(request.POST or None, request.FILES or None, instance=facture)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                facture = form.save()
                enregistrer_evenement_campagne(
                    commande.campagne, request.user,
                    f'{commande.reference} · Facture {facture.numero} · {facture.get_etat_display()}',
                )
        except IntegrityError:
            form.add_error('numero', 'Cette facture est déjà enregistrée pour ce bon de commande.')
        else:
            return redirect('dossier_commande_detail', pk=pk, commande_pk=commande_pk)
    return afficher_formulaire(
        request, f'Facture prestataire · {commande.reference}', reverse('dossier_commande_detail', args=[pk, commande_pk]), form,
        campagne=commande.campagne, variant='suivi',
    )


@staff_required
def facture_document(request, pk, commande_pk, facture_pk):
    facture = get_object_or_404(
        FacturePrestataire.objects.only('fichier', 'nom_fichier'),
        commande__campagne_id=pk, commande_id=commande_pk, pk=facture_pk,
    )
    return fichier_prive(facture.fichier, facture.nom_fichier)


@staff_required
@require_http_methods(['GET', 'POST'])
def pose_modifier(request, pk, pose_pk=None):
    campagne = get_object_or_404(Campagne, pk=pk)
    if not pose_pk and not affiches_pretes(campagne):
        messages.error(request, 'Enregistrez la réception des affiches avant de préparer les poses.')
        return redirect(reverse('campagne_suivi', args=[pk]) + '#poses')
    pose = get_object_or_404(campagne.poses.defer('photo_pige'), pk=pose_pk) if pose_pk else PoseDossier(campagne=campagne)
    form = PoseForm(request.POST or None, request.FILES or None, instance=pose)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                pose = form.save()
                enregistrer_evenement_campagne(
                    campagne, request.user, f'{pose.emplacement} · {pose.get_etat_display()} · Pige {pose.get_pige_display().lower()}',
                )
        except IntegrityError:
            form.add_error('face', 'Cette face figure déjà dans le suivi des poses.')
        else:
            messages.success(request, 'Pose enregistrée.')
            return redirect(reverse('campagne_suivi', args=[pk]) + '#poses')
    return afficher_formulaire(
        request, 'Suivi de la pose', reverse('campagne_suivi', args=[pk]) + '#poses', form, campagne=campagne,
        variant='suivi',
    )


@staff_required
def pose_photo(request, pk, pose_pk):
    pose = get_object_or_404(PoseDossier.objects.only('photo_pige', 'nom_photo'), campagne_id=pk, pk=pose_pk)
    if request.GET.get('apercu'):
        return apercu_photo(pose.photo_pige, miniature=request.GET['apercu'] == 'miniature')
    return fichier_prive(pose.photo_pige, pose.nom_photo)


def apercu_photo(contenu, miniature):
    if not contenu:
        raise Http404
    try:
        with Image.open(BytesIO(contenu)) as source:
            photo = ImageOps.exif_transpose(source).convert('RGB')
            photo.thumbnail((480, 480) if miniature else (1800, 1800))
            resultat = BytesIO()
            photo.save(resultat, format='JPEG', quality=86)
            resultat.seek(0)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise Http404 from exc
    response = FileResponse(resultat, content_type='image/jpeg')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@staff_required
def pige_drive_apercu(request, pk, fichier_pk):
    fichier = get_object_or_404(
        PigeFichier.objects.only('drive_file_id'), Q(campagne_id=pk) | Q(pose__campagne_id=pk), pk=fichier_pk,
    )
    try:
        contenu = download_photo(get_drive_service(), fichier.drive_file_id)
    except DrivePigesError as exc:
        raise Http404 from exc
    return apercu_photo(contenu, miniature=request.GET.get('apercu') == 'miniature')


@staff_required
@require_http_methods(['GET', 'POST'])
def pige_pose(request, pk, pose_pk):
    pose = get_object_or_404(
        PoseDossier.objects.defer('photo_pige').select_related('campagne'),
        campagne_id=pk, pk=pose_pk, etat=PoseDossier.Etat.POSEE, date_pose__isnull=False,
    )
    form = PigePoseForm(request.POST or None, request.FILES or None, instance=pose)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            form.save()
            if pose.pige not in (PoseDossier.Pige.VALIDEE, PoseDossier.Pige.NON_REQUISE):
                Campagne.objects.filter(pk=pk, piges_remises_le__isnull=False).update(piges_remises_le=None)
            enregistrer_evenement_campagne(pose.campagne, request.user, f'{pose.emplacement} · Pige {pose.get_pige_display().lower()}')
        messages.success(request, 'Pige enregistrée.')
        return redirect(reverse('campagne_suivi', args=[pk]) + '#poses')
    return afficher_formulaire(
        request, f'Pige · {pose.emplacement}', reverse('campagne_suivi', args=[pk]) + '#poses',
        form, campagne=pose.campagne, pose_pige=pose, variant='suivi',
    )


@staff_required
@require_POST
def poses_importer(request, pk):
    campagne = get_object_or_404(Campagne, pk=pk)
    if not affiches_pretes(campagne):
        messages.error(request, 'Enregistrez la réception des affiches avant de préparer les poses.')
        return redirect(reverse('campagne_suivi', args=[pk]) + '#poses')
    affiches = list(affiches_posables(campagne)[:2])
    visuel = affiches[0] if len(affiches) == 1 else None
    with transaction.atomic():
        nombre = 0
        for face in faces_de_la_campagne(campagne).select_related('support'):
            _, creee = campagne.poses.get_or_create(face=face, defaults={'emplacement': str(face)[:220], 'visuel': visuel})
            nombre += creee
        for reference, emplacement in faces_confreres_de_la_campagne(campagne):
            _, creee = campagne.poses.get_or_create(
                reference_confrere=reference, defaults={'emplacement': emplacement[:220], 'visuel': visuel},
            )
            nombre += creee
        if nombre:
            enregistrer_evenement_campagne(campagne, request.user, f'{nombre} face(s) ajoutée(s) au suivi de pose')
    return redirect(reverse('campagne_suivi', args=[pk]) + '#poses')
