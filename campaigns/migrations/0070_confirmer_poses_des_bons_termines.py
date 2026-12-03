from django.db import migrations, models


def confirmer_poses_existantes(apps, schema_editor):
    pose = apps.get_model('campaigns', 'PoseExploitation')
    commande = apps.get_model('campaigns', 'CommandeExploitation')
    db = schema_editor.connection.alias
    date_fin = commande.objects.using(db).filter(pk=models.OuterRef('commande_id')).values('termine_le')[:1]
    pose.objects.using(db).filter(
        etat='prevue', commande__nature='pose', commande__annulee_le__isnull=True,
        commande__termine_le__isnull=False, ligne_commande__commande_id=models.F('commande_id'),
        ligne_commande__quantite_realisee=models.F('ligne_commande__quantite'),
    ).update(etat='posee', date_pose=models.Subquery(date_fin))


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0069_annulation_pour_affiches_client')]

    operations = [migrations.RunPython(confirmer_poses_existantes, migrations.RunPython.noop)]
