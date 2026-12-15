from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_initial'),
        ('inventory', '0047_signalement_equipement'),
    ]

    operations = [
        migrations.AddField(
            model_name='maintenance',
            name='suivi_etat_initial',
            field=models.CharField(
                blank=True,
                choices=[
                    ('bon', 'Bon état'),
                    ('a_maintenir', 'Signal'),
                    ('panne', 'En panne'),
                    ('deplacement', 'En déplacement'),
                ],
                max_length=20,
                verbose_name='État initial du suivi',
            ),
        ),
        migrations.AddField(
            model_name='maintenance',
            name='resolue_le',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Dossier résolu le'),
        ),
        migrations.AddField(
            model_name='maintenance',
            name='resolue_par',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='maintenances_resolues',
                to=settings.AUTH_USER_MODEL,
                verbose_name='Dossier résolu par',
            ),
        ),
    ]
