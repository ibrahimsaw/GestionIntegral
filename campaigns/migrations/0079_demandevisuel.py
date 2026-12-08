from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("campaigns", "0078_finance_clients_amortissements")]

    operations = [
        migrations.CreateModel(
            name="DemandeVisuel",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("nom", models.CharField(max_length=255)),
                ("contenu", models.BinaryField(editable=False)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("demande", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                                              related_name="visuels", to="campaigns.demandereservation")),
            ],
        ),
    ]
