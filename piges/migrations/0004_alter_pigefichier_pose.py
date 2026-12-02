import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('campaigns', '0065_renommer_dossier_en_exploitation'),
        ('piges', '0003_pigefichier_pose'),
    ]

    operations = [
        migrations.AlterField(
            model_name='pigefichier',
            name='pose',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='photos_drive',
                to='campaigns.poseexploitation',
            ),
        ),
    ]
