import django.db.models.deletion
from django.db import migrations, models
from django.db.models import Q


def rattacher_les_elements(apps, schema_editor):
    db = schema_editor.connection.alias
    dossiers = apps.get_model('campaigns', 'Dossier').objects.using(db)
    campagnes = apps.get_model('campaigns', 'Campagne').objects.using(db)
    reservations = apps.get_model('campaigns', 'Reservation').objects.using(db)
    commandes = apps.get_model('campaigns', 'CommandeDossier').objects.using(db)
    poses = apps.get_model('campaigns', 'PoseDossier').objects.using(db)
    if dossiers.filter(demande__isnull=True).exists():
        raise RuntimeError('Rattachez les anciens dossiers à leur demande avant cette migration.')

    for dossier in dossiers.select_related('demande').defer('fichier_bc_client').order_by('pk').iterator():
        demande = dossier.demande
        reservations.filter(
            pk__in=[demande.reservation_id, dossier.reservation_id], dossier__isnull=True,
        ).update(dossier_id=dossier.pk)
        campagnes.filter(
            pk__in=[demande.campagne_id, dossier.campagne_id], dossier__isnull=True,
        ).update(dossier_id=dossier.pk)
        campagne_pk = dossier.campagne_id or demande.campagne_id
        suivi_existant = (
            dossier.piges_remises_le or dossier.affiches_client_recues_le
            or commandes.filter(dossier_id=dossier.pk).exists()
            or poses.filter(dossier_id=dossier.pk).exists()
        )
        if not suivi_existant:
            continue
        if not campagne_pk or not campagnes.filter(pk=campagne_pk, dossier_id=dossier.pk).exists():
            raise RuntimeError(f'Le dossier {dossier.pk} contient un suivi sans campagne correspondante.')
        campagnes.filter(pk=campagne_pk).update(
            piges_remises_le=dossier.piges_remises_le,
            affiches_client_recues_le=dossier.affiches_client_recues_le,
        )
        commandes.filter(dossier_id=dossier.pk).update(campagne_id=campagne_pk)
        poses.filter(dossier_id=dossier.pk).update(campagne_id=campagne_pk)


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0059_dossiers_depuis_demandes')]
    operations = [
        migrations.AddField(
            model_name='reservation', name='dossier',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='reservations', to='campaigns.dossier'),
        ),
        migrations.AddField(
            model_name='campagne', name='dossier',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='campagnes', to='campaigns.dossier'),
        ),
        migrations.AddField(
            model_name='campagne', name='piges_remises_le',
            field=models.DateField(blank=True, null=True, verbose_name='Piges remises au client le'),
        ),
        migrations.AddField(
            model_name='campagne', name='affiches_client_recues_le',
            field=models.DateField(blank=True, null=True, verbose_name='Affiches fournies par le client reçues le'),
        ),
        migrations.AddField(
            model_name='commandedossier', name='campagne',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='commandes_prestataires', to='campaigns.campagne'),
        ),
        migrations.AddField(
            model_name='posedossier', name='campagne',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='poses', to='campaigns.campagne'),
        ),
        migrations.RunPython(rattacher_les_elements),
        migrations.AlterField(
            model_name='dossier', name='demande',
            field=models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, to='campaigns.demandereservation'),
        ),
        migrations.RemoveField(model_name='dossier', name='reservation'),
        migrations.RemoveField(model_name='dossier', name='campagne'),
        migrations.RemoveField(model_name='dossier', name='piges_remises_le'),
        migrations.RemoveField(model_name='dossier', name='affiches_client_recues_le'),
        migrations.RemoveConstraint(model_name='posedossier', name='dossier_pose_face_unique'),
        migrations.RemoveConstraint(model_name='posedossier', name='dossier_pose_face_confrere_unique'),
        migrations.RemoveField(model_name='posedossier', name='dossier'),
        migrations.RemoveField(model_name='commandedossier', name='dossier'),
        migrations.AlterField(
            model_name='commandedossier', name='campagne',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='commandes_prestataires', to='campaigns.campagne'),
        ),
        migrations.AlterField(
            model_name='posedossier', name='campagne',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='poses', to='campaigns.campagne'),
        ),
        migrations.AlterField(
            model_name='posedossier', name='commande',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='campaigns.commandedossier'),
        ),
        migrations.AddConstraint(
            model_name='posedossier', constraint=models.UniqueConstraint(fields=('campagne', 'face'), name='campagne_pose_face_unique'),
        ),
        migrations.AddConstraint(
            model_name='posedossier', constraint=models.UniqueConstraint(fields=('campagne', 'reference_confrere'), name='campagne_pose_confrere_unique'),
        ),
        migrations.AddField(
            model_name='evenementdossier', name='campagne',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='historique_prestations', to='campaigns.campagne'),
        ),
        migrations.AlterField(
            model_name='evenementdossier', name='dossier',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='historique', to='campaigns.dossier'),
        ),
        migrations.AddConstraint(
            model_name='evenementdossier',
            constraint=models.CheckConstraint(
                condition=Q(dossier__isnull=False, campagne__isnull=True) | Q(dossier__isnull=True, campagne__isnull=False),
                name='evenement_dossier_ou_campagne',
            ),
        ),
    ]
