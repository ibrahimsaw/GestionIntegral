from django.db import migrations, models


def transferer(apps, schema_editor):
    db = schema_editor.connection.alias
    fournisseurs = apps.get_model("inventory", "Fournisseur").objects.using(db)
    liens = fournisseurs.exclude(ancien_prestataire_id=None).values_list("ancien_prestataire_id", "pk")
    for nom in ("TarifPrestataire", "CommandeExploitation"):
        objets = apps.get_model("campaigns", nom).objects.using(db)
        for ancien, nouveau in liens:
            objets.filter(prestataire_id=ancien).update(partenaire_id=nouveau)
        if objets.filter(partenaire_id=None).exists():
            raise RuntimeError(f"Transfert incomplet pour {nom}.")


class Migration(migrations.Migration):
    dependencies = [
        ("campaigns", "0080_reservation_auto_generee_et_type_support"),
        ("integrations", "0004_fournisseur_unique"),
    ]
    operations = [
        migrations.AddField("tarifprestataire", "partenaire", models.ForeignKey(
            "inventory.fournisseur", models.PROTECT, related_name="tarifs", null=True)),
        migrations.AddField("commandeexploitation", "partenaire", models.ForeignKey(
            "inventory.fournisseur", models.PROTECT, null=True)),
        migrations.RunPython(transferer),
        migrations.RemoveField("tarifprestataire", "prestataire"),
        migrations.RemoveField("commandeexploitation", "prestataire"),
        migrations.RenameField("tarifprestataire", "partenaire", "prestataire"),
        migrations.RenameField("commandeexploitation", "partenaire", "prestataire"),
        migrations.AlterField("tarifprestataire", "prestataire", models.ForeignKey(
            "inventory.fournisseur", models.PROTECT, related_name="tarifs")),
        migrations.AlterField("commandeexploitation", "prestataire", models.ForeignKey(
            "inventory.fournisseur", models.PROTECT)),
        migrations.DeleteModel("Prestataire"),
    ]
