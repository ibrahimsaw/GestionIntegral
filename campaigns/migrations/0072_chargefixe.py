import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('campaigns', '0071_valider_les_piges_deposees'),
        ('inventory', '0040_facepanneau_taxe_mensuelle_fcfa_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='ChargeFixe',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('libelle', models.CharField(max_length=120, verbose_name='Nom de la taxe')),
                ('ville', models.CharField(max_length=100)),
                ('montant_mensuel_par_face', models.DecimalField(
                    decimal_places=2, max_digits=14, validators=[django.core.validators.MinValueValidator(0)],
                    verbose_name='Montant mensuel par face (FCFA)',
                )),
                ('active', models.BooleanField(default=True, verbose_name='Règle active')),
                ('formats', models.ManyToManyField(related_name='charges_fixes', to='inventory.formatsupport')),
            ],
            options={'ordering': ['ville', 'libelle', 'pk']},
        ),
    ]
