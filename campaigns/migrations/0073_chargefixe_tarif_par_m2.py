import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0072_chargefixe')]

    operations = [
        migrations.AlterField(
            model_name='chargefixe', name='montant_mensuel_par_face',
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=14, null=True,
                validators=[django.core.validators.MinValueValidator(0)], verbose_name='Montant mensuel par face (FCFA)',
            ),
        ),
        migrations.AddField(
            model_name='chargefixe', name='montant_par_m2',
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=14, null=True,
                validators=[django.core.validators.MinValueValidator(0)], verbose_name='Montant (FCFA/m²)',
            ),
        ),
    ]
