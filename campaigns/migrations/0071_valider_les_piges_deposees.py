from django.db import migrations, models


def valider_les_piges_deposees(apps, schema_editor):
    pose = apps.get_model('campaigns', 'PoseExploitation')
    fichier = apps.get_model('piges', 'PigeFichier')
    db = schema_editor.connection.alias
    fichiers_drive = fichier.objects.using(db).filter(
        pose_id=models.OuterRef('pk'), campagne_id=models.OuterRef('campagne_id'),
    ).exclude(drive_file_id='')
    pose.objects.using(db).filter(etat='posee', pige='recue').filter(
        models.Q(models.Exists(fichiers_drive))
        | (models.Q(photo_pige__isnull=False) & ~models.Q(nom_photo='')),
    ).update(pige='validee')


class Migration(migrations.Migration):
    dependencies = [
        ('campaigns', '0070_confirmer_poses_des_bons_termines'),
        ('piges', '0004_alter_pigefichier_pose'),
    ]

    operations = [migrations.RunPython(valider_les_piges_deposees, migrations.RunPython.noop)]
