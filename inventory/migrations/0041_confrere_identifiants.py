from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('inventory', '0040_facepanneau_taxe_mensuelle_fcfa_and_more')]

    operations = [
        migrations.AddField(
            model_name='confrere', name='rccm',
            field=models.CharField(blank=True, max_length=100, verbose_name='RCCM'),
        ),
        migrations.AddField(
            model_name='confrere', name='boite_postale',
            field=models.CharField(blank=True, max_length=100, verbose_name='Boîte postale'),
        ),
        migrations.AddField(
            model_name='confrere', name='ifu',
            field=models.CharField(blank=True, max_length=50, verbose_name='IFU'),
        ),
    ]
