import logging
from pathlib import PurePosixPath

from django.core.exceptions import ValidationError
from django.db import transaction

from inventory.models import FacePanneau, SupportConfrere

from .confrere_disponibilite import verifier_disponibilite_confreres
from .exploitation_progression import verifier_periode_campagne
from .models import Campagne, CampagneVisuel, DemandeReservation, LigneCampagne, Reservation, normaliser_panneaux_confreres

logger = logging.getLogger(__name__)

CHAMPS_CAMPAGNE = (
    'client_id', 'agence_id', 'annonceur', 'nom', 'exploitation_id', 'type_support',
    'est_mere', 'lieu', 'prix', 'prix_affichage', 'prix_impression',
    'prix_faces_par_format', 'frais_faces_par_format', 'tarif_faces_par_periode',
    'duree_passage', 'frequence', 'nombre_visuels', 'tranches_horaires', 'notes',
)
CHAMPS_LIGNE = (
    'support_id', 'face_id', 'emplacement_id', 'ordre_dans_boucle', 'notes',
    'duree_passage', 'frequence', 'tranches_horaires',
)


def periode_reconduite(source, debut, fin, periode_debut, periode_fin):
    """Conserve la position dans le calendrier et les bornes liées à la campagne."""
    decalage = debut - source.date_debut
    nouveau_debut = periode_debut + decalage
    nouvelle_fin = fin if periode_fin == source.date_fin else periode_fin + decalage
    if not debut <= nouveau_debut <= nouvelle_fin <= fin:
        raise ValidationError('La nouvelle période est trop courte pour reprendre tout le programme.')
    return nouveau_debut, nouvelle_fin


def copier_media(source, destination, fichiers_crees):
    if source:
        with source.open('rb') as fichier:
            destination.save(PurePosixPath(source.name).name, fichier, save=False)
        fichiers_crees.append((destination.storage, destination.name))


def verifier_supports(lignes, panneaux, debut, fin, reservation_id=None):
    faces = FacePanneau.objects.select_for_update().filter(
        pk__in={ligne.face_id for ligne in lignes if ligne.face_id},
    ).order_by('pk').select_related('support')
    indisponibles = [
        str(face) for face in faces
        if not face.support.actif or not face.is_disponibles(debut, fin, exclude_reservation_id=reservation_id)
    ]
    for ligne in lignes:
        if not ligne.face_id and ligne.support_id and not ligne.support.actif:
            indisponibles.append(ligne.support.code)
        if ligne.emplacement_id and (
            not ligne.emplacement.marche.actif
            or ligne.emplacement.lignes_campagne.filter(
                campagne__date_debut__lte=fin, campagne__date_fin__gte=debut,
            ).exclude(campagne__statut__in=[Campagne.STATUT_BROUILLON, Campagne.STATUT_ANNULEE]).exists()
        ):
            indisponibles.append(str(ligne.emplacement))
    if indisponibles:
        raise ValidationError('Emplacements indisponibles sur cette période : %(emplacements)s.', params={
            'emplacements': ', '.join(indisponibles),
        })

    supports = SupportConfrere.objects.filter(
        pk__in={panneau['support_id'] for panneau in panneaux if panneau.get('support_id')},
        archive=False, confrere__archive=False,
    ).in_bulk()
    for panneau in panneaux:
        if panneau.get('support_id'):
            support = supports.get(panneau['support_id'])
            if not support or not set(panneau['faces']).issubset(support.codes_faces):
                raise ValidationError('Un support ou une face confrère de la campagne d’origine a été retiré.')
    verifier_disponibilite_confreres(panneaux, debut, fin, reservation_id=reservation_id)


def reconduire_campagne(source, debut, fin, utilisateur):
    fichiers_crees = []

    def copier_campagne(original, date_debut, date_fin, parente=None):
        lignes = list(original.lignes.select_related('support', 'emplacement__marche'))
        panneaux = [
            {cle: valeur for cle, valeur in panneau.items() if cle != 'reservation_source_id'}
            for panneau in normaliser_panneaux_confreres(original.panneaux_confreres)
        ]
        verifier_supports(lignes, panneaux, date_debut, date_fin, original.reservation_origine_id)
        nouvelle = Campagne.objects.create(
            **{champ: getattr(original, champ) for champ in CHAMPS_CAMPAGNE},
            date_debut=date_debut, date_fin=date_fin, campagne_parente=parente,
            reservation_origine_id=original.reservation_origine_id,
            statut=Campagne.STATUT_BROUILLON, actif=False, created_by=utilisateur,
            panneaux_confreres=panneaux, impression_par_client=original.affiches_fournies_par_client,
        )
        for visuel in original.visuels.all():
            copie = CampagneVisuel(campagne=nouvelle, numero_affiche=visuel.numero_affiche)
            copier_media(visuel.fichier, copie.fichier, fichiers_crees)
            copie.save()
        for ligne in lignes:
            copie = LigneCampagne(campagne=nouvelle, **{champ: getattr(ligne, champ) for champ in CHAMPS_LIGNE})
            if ligne.date_debut or ligne.date_fin:
                debut_ligne, fin_ligne = periode_reconduite(
                    original, date_debut, date_fin,
                    max(ligne.date_debut or original.date_debut, original.date_debut),
                    min(ligne.date_fin or original.date_fin, original.date_fin),
                )
                copie.date_debut = debut_ligne if ligne.date_debut else None
                copie.date_fin = fin_ligne if ligne.date_fin else None
            copier_media(ligne.visuel, copie.visuel, fichiers_crees)
            copie.save()
        for enfant in original.sous_campagnes.all():
            copier_campagne(enfant, *periode_reconduite(
                original, date_debut, date_fin, enfant.date_debut, enfant.date_fin,
            ), parente=nouvelle)
        nouvelle.historique_prestations.create(
            auteur=utilisateur, description=f'Reconduction de la campagne {original.reference}',
        )
        return nouvelle

    try:
        with transaction.atomic():
            if source.exploitation_id or source.reservation_origine_id:
                dossier = source.exploitation
                reservation = source.reservation_origine
                demande = DemandeReservation.objects.select_for_update().get(pk=dossier.demande_id) if dossier else None
                if reservation:
                    reservation = Reservation.objects.select_for_update().get(pk=reservation.pk)
                verifier_periode_campagne(
                    debut, fin, dossier.campagnes.all() if dossier else reservation.campagnes_issues.all(),
                    demande=demande, reservation=reservation,
                )
            source = Campagne.objects.select_for_update().get(pk=source.pk)
            if (debut, fin) == (source.date_debut, source.date_fin):
                raise ValidationError('Choisissez une nouvelle période pour reconduire la campagne.')
            return copier_campagne(source, debut, fin)
    except Exception:
        for stockage, fichier in reversed(fichiers_crees):
            try:
                stockage.delete(fichier)
            except OSError:
                logger.exception('Impossible de retirer le fichier de reconduction %s', fichier)
        raise
