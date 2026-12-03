import json
from collections import defaultdict

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from accounts.decorators import StaffRequiredMixin
from campaigns.models import Campagne, EvenementExploitation, LigneCampagne, PoseExploitation

from .drive_piges import (
    DrivePigesError,
    build_photo_filename,
    build_photo_prefix,
    delete_photo,
    get_drive_service,
    get_next_photo_number,
    get_or_create_campaign_folder,
    upload_photo,
    upload_video,
)
from .forms import ERREUR_LIMITE_PHOTOS, MAX_PHOTOS_PAR_FACE, PigeFichierMetadataForm, PigesLotForm, PigesUploadForm
from .models import PigeFichier
from .presentation import identifier_face_pose


class PigesUploadView(StaffRequiredMixin, View):
    template_name = 'piges/upload.html'

    def get_campagne(self, campagne_pk):
        return get_object_or_404(
            Campagne.objects.select_related('client'),
            pk=campagne_pk,
        )

    def poses_disponibles(self, campagne):
        return (
            campagne.poses.select_related('face__support')
            .exclude(etat=PoseExploitation.Etat.ANNULEE)
            .filter(Q(commande__isnull=True) | Q(commande__termine_le__isnull=False, commande__annulee_le__isnull=True))
            .order_by('emplacement', 'pk')
        )

    def get(self, request, campagne_pk):
        campagne = self.get_campagne(campagne_pk)
        if self.pige_par_pose(campagne):
            return redirect('piges:upload_lot', campagne_pk=campagne.pk)
        form = PigesUploadForm(campagne=campagne)
        return render(request, self.template_name, {'campagne': campagne, 'form': form})

    def post(self, request, campagne_pk):
        campagne = self.get_campagne(campagne_pk)
        if self.pige_par_pose(campagne):
            return redirect('piges:upload_lot', campagne_pk=campagne.pk)
        form = PigesUploadForm(request.POST, request.FILES, campagne=campagne)
        contexte = {'campagne': campagne, 'form': form}
        if not form.is_valid():
            return render(request, self.template_name, contexte)
        destination = reverse('campagne_detail', args=[campagne.pk])
        return self.envoyer(request, campagne, [(None, form.cleaned_data)], destination, contexte)

    @staticmethod
    def cible(campagne, pose, donnees):
        ligne = (
            campagne.lignes.filter(face_id=pose.face_id).order_by('pk').first() if pose and pose.face_id
            else donnees.get('ligne')
        )
        support = ligne.support or (ligne.face.support if ligne.face_id else None) if ligne else None
        if pose:
            support = pose.face.support if pose.face_id else support
            support_name = pose.emplacement[:200]
            city = support.ville if support else ''
        elif support:
            support_name = support.nom
            city = support.ville
        else:
            support_name = f"{ligne.emplacement.marche.nom} {ligne.emplacement.code}"
            city = ligne.emplacement.marche.ville
        photo_date = donnees['date_prise']
        photos = donnees['photos']

        return ligne, support, support_name, city, photo_date, photos

    def envoyer(self, request, campagne, groupes, destination, contexte):
        transfert = self.transfert_drive(request.user, campagne, groupes)
        if request.headers.get('Accept') == 'application/x-ndjson':
            def flux():
                for evenement in transfert:
                    if evenement['phase'] == 'fin':
                        evenement['destination'] = destination
                    yield json.dumps(evenement) + '\n'

            return StreamingHttpResponse(flux(), content_type='application/x-ndjson', headers={
                'Cache-Control': 'no-store, no-transform',
                'X-Accel-Buffering': 'no',
                'X-Content-Type-Options': 'nosniff',
            })

        for resultat in transfert:
            pass
        uploaded_count = resultat['envoyes']
        erreur = resultat.get('erreur')
        if erreur:
            if not uploaded_count:
                return self.erreur_envoi(request, contexte, erreur)
            messages.warning(request, f"{uploaded_count} fichier(s) envoyé(s). L’envoi a été interrompu : {erreur}")
        else:
            messages.success(request, f"{uploaded_count} fichier(s) envoyé(s) dans le dossier Google Drive de la campagne.")
        return redirect(destination)

    def transfert_drive(self, utilisateur, campagne, groupes):
        total_fichiers = sum(len(donnees['photos']) for _, donnees in groupes)
        yield {'phase': 'drive', 'envoyes': 0, 'total': total_fichiers}
        try:
            service = get_drive_service()
            folder = get_or_create_campaign_folder(
                service,
                campagne.client.nom,
                campagne.reference,
                campagne.lien_piges,
            )
        except DrivePigesError as exc:
            yield {'phase': 'fin', 'envoyes': 0, 'total': total_fichiers, 'erreur': str(exc)}
            return

        uploaded_count = 0
        upload_error = None
        for pose, donnees in groupes:
            ligne, support, support_name, city, photo_date, photos = self.cible(campagne, pose, donnees)
            groupe_count = 0
            prefix = build_photo_prefix(city, support_name, photo_date)
            for uploaded_file in photos:
                yield {
                    'phase': 'drive', 'envoyes': uploaded_count, 'total': total_fichiers,
                    'fichier': uploaded_file.name,
                }
                try:
                    with transaction.atomic():
                        if not uploaded_file.name.lower().endswith('.mp4'):
                            self.verifier_limite_photos(campagne, pose, ligne)
                        sequence_number = get_next_photo_number(
                            service,
                            folder.folder_id,
                            prefix,
                        )
                        filename = build_photo_filename(prefix, sequence_number)
                        envoyer = upload_photo
                        if uploaded_file.name.lower().endswith('.mp4'):
                            filename = f'{prefix}_{sequence_number}.mp4'
                            envoyer = upload_video
                        drive_file_id = envoyer(
                            service,
                            folder.folder_id,
                            uploaded_file,
                            filename,
                        )
                        PigeFichier.objects.create(
                            campagne=campagne, ligne=ligne, pose=pose, support=support,
                            support_nom=support_name, ville=city or '', date_prise=photo_date,
                            nom_fichier=filename, drive_file_id=drive_file_id, ajoute_par=utilisateur,
                        )
                        if pose:
                            poses = PoseExploitation.objects.filter(pk=pose.pk)
                            poses.filter(date_pose__isnull=True).update(date_pose=photo_date)
                            poses.update(etat=PoseExploitation.Etat.POSEE, pige=PoseExploitation.Pige.VALIDEE)
                            Campagne.objects.filter(pk=campagne.pk, piges_remises_le__isnull=False).update(piges_remises_le=None)
                        if not uploaded_count and not campagne.lien_piges:
                            Campagne.objects.filter(pk=campagne.pk, lien_piges='').update(lien_piges=folder.web_view_link)
                        if pose and not groupe_count:
                            EvenementExploitation.objects.create(
                                campagne=campagne, auteur=utilisateur,
                                description=f'{pose.emplacement} · Preuves de pige déposées sur Drive',
                            )
                    uploaded_count += 1
                    groupe_count += 1
                    yield {'phase': 'drive', 'envoyes': uploaded_count, 'total': total_fichiers}
                except DrivePigesError as exc:
                    upload_error = f"{support_name} / {uploaded_file.name} : {exc}"
                    break
            if upload_error:
                break

        yield {'phase': 'fin', 'envoyes': uploaded_count, 'total': total_fichiers, 'erreur': upload_error}

    @staticmethod
    def verifier_limite_photos(campagne, pose, ligne):
        if pose:
            pose = PoseExploitation.objects.select_for_update().only('nom_photo').get(pk=pose.pk)
            fichiers = pose.photos_drive.all()
            photo_locale = int(bool(pose.nom_photo))
        elif ligne and ligne.face_id:
            LigneCampagne.objects.select_for_update().only('pk').get(pk=ligne.pk)
            fichiers = PigeFichier.objects.filter(campagne=campagne, ligne=ligne)
            photo_locale = 0
        else:
            return
        if fichiers.exclude(nom_fichier__iendswith='.mp4').count() + photo_locale >= MAX_PHOTOS_PAR_FACE:
            raise DrivePigesError(ERREUR_LIMITE_PHOTOS)

    def erreur_envoi(self, request, contexte, erreur):
        contexte['form'].add_error(None, erreur)
        return render(request, self.template_name, contexte, status=503)

    @staticmethod
    def pige_par_pose(campagne):
        return not campagne.est_mere and bool(
            campagne.poses.exists() or (
                campagne.exploitation_id and (campagne.panneaux_confreres or campagne.lignes.filter(face__isnull=False).exists())
            )
        )


class PigesLotUploadView(PigesUploadView):
    def contexte(self, request, campagne):
        par_pose = self.pige_par_pose(campagne)
        eligibles = (
            self.poses_disponibles(campagne) if par_pose
            else PigesUploadForm(campagne=campagne, inclure_lignes_couvertes=True).fields['ligne'].queryset
        )
        cibles = {f'preuve_{cible.pk}': cible for cible in eligibles}
        champ_cible = 'pose_id' if par_pose else 'ligne_id'
        fichiers_par_cible = defaultdict(list)
        fichiers = PigeFichier.objects.filter(**{f'{champ_cible}__in': [cible.pk for cible in cibles.values()]})
        for fichier in fichiers:
            fichiers_par_cible[getattr(fichier, champ_cible)].append(fichier)
        places_photos = {
            nom: max(0, MAX_PHOTOS_PAR_FACE - sum(not fichier.est_video for fichier in fichiers_par_cible[cible.pk])
                     - int(par_pose and bool(cible.nom_photo)))
            for nom, cible in cibles.items() if par_pose or cible.face_id
        }
        donnees = (request.POST, request.FILES) if request.method == 'POST' else ()
        form = PigesLotForm(*donnees, cibles=cibles, par_pose=par_pose, places_photos=places_photos)
        groupes = {}
        for nom, cible in cibles.items():
            cle, emplacement, face = self.identifier_emplacement(cible, par_pose)
            groupe = groupes.setdefault(cle, {'emplacement': emplacement, 'faces': []})
            groupe['faces'].append({
                'libelle': face,
                'champ': form[nom],
                'statut': cible.get_pige_display() if par_pose else '',
                'fichiers': fichiers_par_cible[cible.pk],
                'places_photos': places_photos.get(nom),
            })
        retour = reverse('campagne_suivi' if par_pose else 'campagne_detail', args=[campagne.pk]) + '#piges'
        return {
            'campagne': campagne, 'form': form, 'groupes_piges': groupes.values(),
            'retour_lot': retour, 'par_pose': par_pose,
        }

    @staticmethod
    def identifier_emplacement(cible, par_pose):
        if par_pose:
            return identifier_face_pose(cible)
        if cible.face_id:
            support = cible.face.support
            return ('support', support.pk), f'{support.code} · {support.nom}', f'Face {cible.face.label}'
        if cible.support_id:
            support = cible.support
            return ('support', support.pk), f'{support.code} · {support.nom}', 'Preuve'
        return ('ligne', cible.pk), PigesUploadForm._label_ligne(cible), 'Preuve'

    def get(self, request, campagne_pk):
        campagne = self.get_campagne(campagne_pk)
        return render(request, self.template_name, self.contexte(request, campagne))

    def post(self, request, campagne_pk):
        campagne = self.get_campagne(campagne_pk)
        contexte = self.contexte(request, campagne)
        form = contexte['form']
        if not form.is_valid():
            return render(request, self.template_name, contexte)
        groupes = [
            (
                cible if form.par_pose else None,
                {'ligne': None if form.par_pose else cible,
                 'date_prise': form.cleaned_data['date_prise'], 'photos': form.cleaned_data[nom]},
            )
            for nom, cible in form.cibles.items() if form.cleaned_data.get(nom)
        ]
        return self.envoyer(request, campagne, groupes, contexte['retour_lot'], contexte)


class PigeFichierUpdateView(StaffRequiredMixin, View):
    template_name = 'piges/photo_form.html'

    def get_pige(self, campagne_pk, pige_pk):
        return get_object_or_404(
            PigeFichier.objects.select_related('campagne'),
            pk=pige_pk,
            campagne_id=campagne_pk,
        )

    def get(self, request, campagne_pk, pige_pk):
        pige = self.get_pige(campagne_pk, pige_pk)
        return render(request, self.template_name, {
            'pige': pige,
            'campagne': pige.campagne,
            'form': PigeFichierMetadataForm(instance=pige),
        })

    def post(self, request, campagne_pk, pige_pk):
        pige = self.get_pige(campagne_pk, pige_pk)
        form = PigeFichierMetadataForm(request.POST, instance=pige)
        if form.is_valid():
            form.save()
            messages.success(request, "La date de prise de vue de la pige a été modifiée.")
            return redirect(f"{reverse('campagne_detail', kwargs={'pk': pige.campagne_id})}#piges")
        return render(request, self.template_name, {
            'pige': pige,
            'campagne': pige.campagne,
            'form': form,
        })


class PigeFichierDeleteView(StaffRequiredMixin, View):
    template_name = 'piges/photo_confirm_delete.html'

    def get_pige(self, campagne_pk, pige_pk):
        return get_object_or_404(
            PigeFichier.objects.select_related('campagne', 'pose').defer('pose__photo_pige'),
            pk=pige_pk,
            campagne_id=campagne_pk,
        )

    @staticmethod
    def retour(request, pige):
        if request.GET.get('retour') == 'lot':
            cible_id = pige.pose_id or pige.ligne_id
            return reverse('piges:upload_lot', args=[pige.campagne_id], fragment=f'preuve_{cible_id}' if cible_id else None)
        vue = 'campagne_suivi' if pige.pose_id else 'campagne_detail'
        return reverse(vue, args=[pige.campagne_id]) + '#piges'

    def get(self, request, campagne_pk, pige_pk):
        pige = self.get_pige(campagne_pk, pige_pk)
        return render(request, self.template_name, {
            'pige': pige,
            'campagne': pige.campagne,
            'retour': self.retour(request, pige),
        })

    def post(self, request, campagne_pk, pige_pk):
        pige = self.get_pige(campagne_pk, pige_pk)
        retour = self.retour(request, pige)
        try:
            service = get_drive_service()
            delete_photo(service, pige.drive_file_id)
        except DrivePigesError as exc:
            return render(request, self.template_name, {
                'pige': pige,
                'campagne': pige.campagne,
                'retour': retour,
                'error': str(exc),
            }, status=503)

        campagne_id = pige.campagne_id
        with transaction.atomic():
            pige.delete()
            if pige.pose_id:
                pose = PoseExploitation.objects.select_for_update().only('nom_photo').get(pk=pige.pose_id)
                if not pose.nom_photo and not pose.photos_drive.exists():
                    PoseExploitation.objects.filter(pk=pose.pk).update(pige=PoseExploitation.Pige.ATTENDUE)
                    Campagne.objects.filter(pk=campagne_id).update(piges_remises_le=None)
        messages.success(request, "La photo a été supprimée de Google Drive et des piges de la campagne.")
        return redirect(retour)
