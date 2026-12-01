from django.db.models import Case, CharField, Exists, OuterRef, Prefetch, Value, When
from django.urls import reverse
from django.utils import timezone

from .dossier_models import CommandeDossier, NaturePrestation, PoseDossier
from .models import (
    Campagne, DemandeReservation, LigneCampagne, Reservation,
    STATUT_ANNULEE, STATUT_CONFIRMEE, STATUT_EN_ATTENTE, STATUT_EXPIREE,
)

ETAPES = {
    'demande': 'Demande',
    'reservation': 'Réservation',
    'campagnes': 'Campagne',
    'refusee': 'Demande refusée',
}

PARCOURS = (
    ('demande', 'Demande'), ('reservation', 'Réservation'), ('campagne', 'Campagne'),
    ('impression', 'Impression'), ('pose', 'Pose'), ('pige', 'Pige'),
)


def jalons(actif, termines=(), ignores=()):
    return [
        {'label': label, 'etat': (
            'ignore' if code in ignores else 'termine' if code in termines
            else 'actif' if code == actif else 'attente'
        )}
        for code, label in PARCOURS
    ]


def parcours_campagne(campagne):
    termines = ['demande'] if campagne.dossier_id else []
    ignores = [] if campagne.dossier_id else ['demande']
    (termines if campagne.reservation_origine_id else ignores).append('reservation')
    actif = 'campagne'
    if campagne.statut != Campagne.STATUT_ANNULEE:
        if campagne.type_support == 'ecran':
            ignores.extend(['impression', 'pose'])
            if campagne.statut == Campagne.STATUT_TERMINEE or campagne.piges_remises_le:
                termines.append('campagne')
                actif = 'pige'
        elif campagne.impression_en_cours or campagne.a_des_faces or campagne.panneaux_confreres or campagne.poses_enregistrees:
            termines.append('campagne')
            actif = 'impression'
            if not campagne.impression_en_cours and (campagne.affiches_client_recues_le or campagne.impression_terminee):
                (termines if campagne.impression_terminee else ignores).append('impression')
                actif = 'pose'
                if campagne.poses_enregistrees and not campagne.poses_a_faire:
                    termines.append('pose')
                    actif = 'pige'
        if actif == 'pige' and campagne.piges_remises_le and not campagne.piges_a_valider:
            termines.append('pige')
            actif = ''
    return {
        'jalons': jalons(actif, termines, ignores),
        'action': action_campagne(campagne),
        'ancre': {'impression': '#impression', 'pose': '#poses', 'pige': '#piges'}.get(actif, ''),
    }


def campagnes_avec_progression(campagnes):
    impressions = CommandeDossier.objects.filter(campagne=OuterRef('pk'), nature=NaturePrestation.IMPRESSION)
    poses = PoseDossier.objects.filter(campagne=OuterRef('pk')).exclude(etat=PoseDossier.Etat.ANNULEE)
    return campagnes.annotate(
        impression_brouillon=Exists(impressions.filter(emis_le__isnull=True)),
        impression_attend_bat=Exists(impressions.filter(emis_le__isnull=False, bat_valide_le__isnull=True, termine_le__isnull=True)),
        impression_attend_lancement=Exists(impressions.filter(bat_valide_le__isnull=False, lance_le__isnull=True, termine_le__isnull=True)),
        impression_en_cours=Exists(impressions.filter(termine_le__isnull=True)),
        impression_terminee=Exists(impressions.filter(termine_le__isnull=False)),
        a_des_faces=Exists(LigneCampagne.objects.filter(campagne=OuterRef('pk'), face__isnull=False)),
        poses_a_faire=Exists(poses.exclude(etat=PoseDossier.Etat.POSEE)),
        poses_enregistrees=Exists(poses),
        piges_a_valider=Exists(poses.exclude(pige__in=[PoseDossier.Pige.VALIDEE, PoseDossier.Pige.NON_REQUISE])),
        piges_validees=Exists(poses.filter(pige=PoseDossier.Pige.VALIDEE)),
    )


def avec_progression(dossiers):
    reservations = Reservation.objects.filter(dossier=OuterRef('pk')).exclude(statut=STATUT_ANNULEE)
    campagnes = Campagne.objects.filter(dossier=OuterRef('pk')).exclude(statut=Campagne.STATUT_ANNULEE)
    return dossiers.annotate(
        etape=Case(
            When(Exists(campagnes), then=Value('campagnes')),
            When(Exists(reservations), then=Value('reservation')),
            When(demande__statut=DemandeReservation.STATUT_REFUSEE, then=Value('refusee')),
            default=Value('demande'), output_field=CharField(),
        ),
    ).prefetch_related(
        Prefetch('reservations', queryset=Reservation.objects.annotate(
            a_une_campagne=Exists(Campagne.objects.filter(reservation_origine=OuterRef('pk')).exclude(statut=Campagne.STATUT_ANNULEE)),
        ).order_by('date_debut', 'pk')),
        Prefetch('campagnes', queryset=campagnes_avec_progression(Campagne.objects.order_by('date_debut', 'pk'))),
    )


def action_reservation(reservation, aujourdhui):
    if reservation.statut == STATUT_ANNULEE:
        return '', ''
    if reservation.statut == STATUT_EXPIREE or timezone.localtime(reservation.date_fin).date() < aujourdhui:
        return 'expiree', 'Vérifier les disponibilités pour une nouvelle période.'
    if reservation.statut == STATUT_EN_ATTENTE:
        return 'confirmer', 'Confirmer la réservation.'
    if reservation.statut == STATUT_CONFIRMEE and not reservation.a_une_campagne:
        return 'campagne', 'Créer une campagne depuis la réservation.'
    return '', ''


def action_campagne(campagne):
    if campagne.statut == Campagne.STATUT_ANNULEE:
        return ''
    if campagne.impression_brouillon:
        return 'Émettre le bon de commande d’impression.'
    if campagne.impression_attend_bat:
        return 'Valider le BAT avec l’imprimeur.'
    if campagne.impression_attend_lancement:
        return 'Enregistrer le lancement de l’impression.'
    if campagne.impression_en_cours:
        return 'Suivre la commande d’impression jusqu’à la réception des affiches.'
    if campagne.poses_a_faire:
        return 'Réaliser ou reprogrammer les poses restantes.'
    if not campagne.poses_enregistrees and (campagne.a_des_faces or campagne.panneaux_confreres):
        if campagne.impression_terminee or campagne.affiches_client_recues_le:
            return 'Préparer les poses des affiches reçues.'
        return 'Vérifier si une impression est nécessaire, puis préparer les poses.'
    if campagne.piges_a_valider:
        return 'Recueillir ou valider les piges.'
    if campagne.piges_validees and not campagne.piges_remises_le:
        return 'Remettre les piges au client.'
    if campagne.statut == Campagne.STATUT_BROUILLON:
        return 'Finaliser la campagne avant son lancement.'
    if campagne.statut == Campagne.STATUT_TERMINEE:
        if not campagne.poses_enregistrees and not campagne.piges_remises_le:
            return 'Vérifier les piges de fin de campagne et les remettre au client.'
        return ''
    if campagne.statut == Campagne.STATUT_A_VENIR:
        return 'Préparer le lancement de la campagne.'
    if campagne.statut == Campagne.STATUT_EN_PAUSE:
        return 'Vérifier les conditions de reprise de la campagne.'
    return 'Suivre la diffusion de la campagne.'


def progression(dossier):
    demande = dossier.demande
    aujourdhui = timezone.localdate()
    campagnes = [(campagne, action_campagne(campagne)) for campagne in dossier.campagnes.all()]
    reservations = [
        (reservation, *action_reservation(reservation, aujourdhui))
        for reservation in dossier.reservations.all()
    ]
    url_demande = reverse('demande_detail', args=[demande.uuid])
    action, lien = '', ''
    if dossier.etape == 'campagnes':
        en_cours = [(campagne, suite) for campagne, suite in campagnes if suite]
        if len(en_cours) > 1:
            action, lien = 'Consulter la prochaine action de chaque campagne.', '#campagnes'
        elif en_cours:
            campagne, action = en_cours[0]
            lien = reverse('campagne_suivi', args=[campagne.pk])
        else:
            action = 'Aucune action de campagne en attente.'
    elif dossier.etape == 'reservation':
        a_confirmer = next((reservation for reservation, code, _ in reservations if code == 'confirmer'), None)
        confirmee = next((reservation for reservation, code, _ in reservations if code == 'campagne'), None)
        if a_confirmer:
            action = 'Confirmer la réservation.'
            lien = reverse('reservation_detail_direct', args=[a_confirmer.pk])
        elif confirmee:
            action = 'Créer une campagne depuis la réservation.'
            lien = reverse('campagne_create', query={'reservation': confirmee.reference})
        else:
            action, lien = 'Vérifier les disponibilités pour une nouvelle réservation.', url_demande
    elif dossier.etape == 'demande':
        action = {
            demande.STATUT_NOUVELLE: 'Examiner la demande.',
            demande.STATUT_EN_COURS: 'Créer une réservation ou passer directement à la campagne.',
            demande.STATUT_BROUILLON: 'Attendre la confirmation du client.',
            demande.STATUT_VALIDEE: 'Consulter la demande validée.',
        }.get(demande.statut, '')
        lien = url_demande

    return {
        'etape': ETAPES[dossier.etape], 'action': action, 'lien': lien,
        'reservations': [(reservation, suite) for reservation, _, suite in reservations], 'campagnes': campagnes,
    }


def parcours_dossier(dossier, suivi):
    campagnes = [(campagne, action) for campagne, action in suivi['campagnes'] if campagne.statut != Campagne.STATUT_ANNULEE]
    if campagnes:
        campagne = next((campagne for campagne, action in campagnes if action), campagnes[0][0])
        return parcours_campagne(campagne)['jalons']
    if dossier.etape == 'reservation':
        if any(reservation.statut == STATUT_CONFIRMEE for reservation, _ in suivi['reservations']):
            return jalons('campagne', ['demande', 'reservation'])
        return jalons('reservation', ['demande'])
    return jalons('demande' if dossier.etape != 'refusee' else '')
