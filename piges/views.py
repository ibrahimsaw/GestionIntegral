import json

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from accounts.decorators import StaffRequiredMixin
from campaigns.models import Campagne, EvenementExploitation, PoseExploitation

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
from .forms import PigeFichierMetadataForm, PigesLotForm, PigesUploadForm
from .models import PigeFichier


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

    def get_pose(self, campagne, pose_pk):
        if pose_pk is not None:
            return get_object_or_404(self.poses_disponibles(campagne), pk=pose_pk)

    def get(self, request, campagne_pk, pose_pk=None):
        campagne = self.get_campagne(campagne_pk)
        if self.pige_par_pose(campagne, pose_pk):
            return redirect(reverse('campagne_suivi', args=[campagne.pk]) + '#piges')
        pose = self.get_pose(campagne, pose_pk)
        form = PigesUploadForm(campagne=campagne, pose=pose)
        return render(
            request,
            self.template_name,
            {'campagne': campagne, 'form': form, 'pose': pose},
        )

    def post(self, request, campagne_pk, pose_pk=None):
        campagne = self.get_campagne(campagne_pk)
        if self.pige_par_pose(campagne, pose_pk):
            return redirect(reverse('campagne_suivi', args=[campagne.pk]) + '#piges')
        pose = self.get_pose(campagne, pose_pk)
        form = PigesUploadForm(
            request.POST,
            request.FILES,
            campagne=campagne, pose=pose,
        )
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {'campagne': campagne, 'form': form, 'pose': pose},
            )

        destination = (
            reverse('campagne_pose_pige', args=[campagne.pk, pose.pk]) if pose
            else reverse('campagne_detail', args=[campagne.pk])
        )
        return self.envoyer(
            request, campagne, [(pose, form.cleaned_data)], destination,
            {'campagne': campagne, 'form': form, 'pose': pose},
        )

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
                    with transaction.atomic():
                        PigeFichier.objects.create(
                            campagne=campagne, ligne=ligne, pose=pose, support=support,
                            support_nom=support_name, ville=city or '', date_prise=photo_date,
                            nom_fichier=filename, drive_file_id=drive_file_id, ajoute_par=utilisateur,
                        )
                        if pose:
                            poses = PoseExploitation.objects.filter(pk=pose.pk)
                            poses.filter(date_pose__isnull=True).update(date_pose=photo_date)
                            poses.update(etat=PoseExploitation.Etat.POSEE, pige=PoseExploitation.Pige.RECUE)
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

    def erreur_envoi(self, request, contexte, erreur):
        contexte['form'].add_error(None, erreur)
        return render(request, self.template_name, contexte, status=503)

    @staticmethod
    def pige_par_pose(campagne, pose_pk):
        return pose_pk is None and not campagne.est_mere and bool(
            campagne.poses.exists() or (
                campagne.exploitation_id and (campagne.panneaux_confreres or campagne.lignes.filter(face__isnull=False).exists())
            )
        )


class PigesLotUploadView(PigesUploadView):
    def contexte(self, request, campagne):
        par_pose = self.pige_par_pose(campagne, None)
        eligibles = (
            self.poses_disponibles(campagne) if par_pose
            else PigesUploadForm(campagne=campagne, par_face=True).fields['ligne'].queryset
        )
        cibles = {f'preuve_{cible.pk}': cible for cible in eligibles}
        donnees = (request.POST, request.FILES) if request.method == 'POST' else ()
        form = PigesLotForm(*donnees, cibles=cibles, par_pose=par_pose)
        groupes = {}
        for nom, cible in cibles.items():
            cle, emplacement, face = self.identifier_emplacement(cible, par_pose)
            groupe = groupes.setdefault(cle, {'emplacement': emplacement, 'faces': []})
            groupe['faces'].append({
                'libelle': face,
                'champ': form[nom],
                'statut': cible.get_pige_display() if par_pose and cible.pige in (
                    PoseExploitation.Pige.RECUE, PoseExploitation.Pige.VALIDEE,
                ) else '',
            })
        retour = reverse('campagne_suivi' if par_pose else 'campagne_detail', args=[campagne.pk]) + '#piges'
        return {
            'campagne': campagne, 'form': form, 'groupes_piges': groupes.values(),
            'retour_lot': retour, 'par_pose': par_pose,
        }

    @staticmethod
    def identifier_emplacement(cible, par_pose):
        if cible.face_id:
            support = cible.face.support
            return ('support', support.pk), f'{support.code} · {support.nom}', f'Face {cible.face.label}'
        if par_pose:
            reference, _, face = (cible.reference_confrere or '').partition(':')
            emplacement = cible.emplacement.rsplit(' — Face ', 1)[0] if face else cible.emplacement
            return ('confrere', reference or cible.pk), emplacement, f'Face {face}' if face else 'Preuve'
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
            PigeFichier.objects.select_related('campagne'),
            pk=pige_pk,
            campagne_id=campagne_pk,
        )

    def get(self, request, campagne_pk, pige_pk):
        pige = self.get_pige(campagne_pk, pige_pk)
        return render(request, self.template_name, {
            'pige': pige,
            'campagne': pige.campagne,
        })

    def post(self, request, campagne_pk, pige_pk):
        pige = self.get_pige(campagne_pk, pige_pk)
        try:
            service = get_drive_service()
            delete_photo(service, pige.drive_file_id)
        except DrivePigesError as exc:
            return render(request, self.template_name, {
                'pige': pige,
                'campagne': pige.campagne,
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
        return redirect(f"{reverse('campagne_detail', kwargs={'pk': campagne_id})}#piges")
