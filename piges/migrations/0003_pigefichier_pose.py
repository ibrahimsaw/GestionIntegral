import django.db.models.deletion
from django.db import migrations, models


def rattacher_photos(apps, schema_editor):
    Pige = apps.get_model('piges', 'PigeFichier')
    Pose = apps.get_model('campaigns', 'PoseDossier')
    db = schema_editor.connection.alias
    poses = {
        (campagne_id, face_id): (pose_id, date_pose)
        for campagne_id, face_id, pose_id, date_pose in Pose.objects.using(db).filter(
            etat='posee', face__isnull=False, date_pose__isnull=False,
        ).values_list('campagne_id', 'face_id', 'pk', 'date_pose')
    }
    for photo, campagne, face, date_prise in Pige.objects.using(db).filter(ligne__face__isnull=False).values_list(
        'pk', 'ligne__campagne_id', 'ligne__face_id', 'date_prise',
    ).iterator():
        pose = poses.get((campagne, face))
        if pose and date_prise >= pose[1]:
            Pige.objects.using(db).filter(pk=photo).update(pose_id=pose[0])
            Pose.objects.using(db).filter(pk=pose[0], pige='attendue').update(pige='recue')


class Migration(migrations.Migration):
    dependencies = [
        ('campaigns', '0061_affiches_et_commandes'),
        ('piges', '0002_remove_pigefichier_reservation_pigefichier_campagne_and_more'),
    ]
    operations = [
        migrations.AddField(
            model_name='pigefichier', name='pose',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='photos_drive', to='campaigns.posedossier'),
        ),
        migrations.RunPython(rattacher_photos, migrations.RunPython.noop),
    ]
