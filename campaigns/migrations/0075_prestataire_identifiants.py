from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0074_chargefixe_date_effet')]

    operations = [
        migrations.AddField(
            model_name='prestataire', name='rccm',
            field=models.CharField(blank=True, max_length=100, verbose_name='RCCM'),
        ),
        migrations.AddField(
            model_name='prestataire', name='boite_postale',
            field=models.CharField(blank=True, max_length=100, verbose_name='Boîte postale'),
        ),
        migrations.AddField(
            model_name='prestataire', name='ifu',
            field=models.CharField(blank=True, max_length=50, verbose_name='IFU'),
        ),
    ]
