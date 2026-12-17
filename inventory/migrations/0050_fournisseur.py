from collections import Counter, defaultdict

from django.db import migrations, models


def normaliser(valeur):
    return " ".join(valeur.split()).casefold()


def fusionner(apps, schema_editor):
    db = schema_editor.connection.alias
    fournisseurs = apps.get_model("inventory", "Fournisseur").objects.using(db)
    anciens = apps.get_model("campaigns", "Prestataire").objects.using(db)
    tiers = apps.get_model("integrations", "TiersSynchronise").objects.using(db)
    par_nom = defaultdict(list)
    par_id = {}
    for f in fournisseurs.all():
        par_nom[normaliser(f.nom)].append(f)
        par_id[f.pk] = f
    noms = Counter(normaliser(n) for n in anciens.values_list("nom", flat=True))
    liens = {t.prestataire_id: t for t in tiers.exclude(prestataire_id=None)}
    occupes = dict(tiers.exclude(confrere_id=None).values_list("confrere_id", "pk"))
    reserves = {t.confrere_id: t.prestataire_id for t in liens.values() if t.confrere_id}
    correspondance = {}
    # Priorité aux liaisons explicites, avant toute comparaison des noms.
    for p in anciens.order_by("pk"):
        t = liens.get(p.pk)
        cle = normaliser(p.nom)
        candidats = par_nom[cle]
        f = None
        if t and t.confrere_id:
            f = par_id[t.confrere_id]
        elif cle and len(candidats) == 1 and noms[cle] == 1:
            f = candidats[0]
        conflit = f and (
            (f.pk in occupes and t and occupes[f.pk] != t.pk)
            or (f.pk in reserves and reserves[f.pk] != p.pk)
            or any(normaliser(a) and normaliser(b) and normaliser(a) != normaliser(b)
                   for a, b in [(p.ifu, f.ifu), (p.rccm, f.rccm)])
            or f.ancien_prestataire_id is not None
        )
        if conflit and t and t.confrere_id:
            raise RuntimeError(f"Vérifier le fournisseur Dolibarr #{t.dolibarr_id} : identifiants contradictoires.")
        valeurs = {k: getattr(p, k) for k in ("telephone", "email", "adresse", "rccm", "ifu", "boite_postale")}
        valeurs["nom_contact"] = p.contact
        if not f or conflit:
            nom = p.nom
            if candidats or fournisseurs.filter(nom=nom).exists():
                suffixe = f" [prestataire {p.pk}]"
                nom = nom[:180-len(suffixe)] + suffixe
            f = fournisseurs.model(nom=nom, confirmation_automatique=False)
            if candidats:
                f.historique_fusion = {"a_verifier": True, "nom": p.nom}
        else:
            f.historique_fusion = {"nom": p.nom, **valeurs}
            if f.archive:
                f.historique_fusion["anciennement_archive"] = True
                f.archive = False
        for champ, valeur in valeurs.items():
            if not getattr(f, champ):
                setattr(f, champ, valeur)
        f.ancien_prestataire_id = p.pk
        f.save(using=db)
        correspondance[p.pk] = f.pk
        if t:
            tiers.filter(pk=t.pk).update(confrere_id=f.pk)
    achats = apps.get_model("inventory", "MaintenancePurchaseOrder").objects.using(db)
    for ancien, nouveau in correspondance.items():
        achats.filter(prestataire_id=ancien).update(partenaire_id=nouveau)
    if achats.filter(prestataire_id__isnull=False, partenaire_id=None).exists():
        raise RuntimeError("Bon de maintenance sans fournisseur.")


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0049_maintenance_repair_actor"),
        ("integrations", "0003_fournisseur_prestataire"),
    ]
    operations = [
        migrations.RenameModel("Confrere", "Fournisseur"),
        migrations.AlterModelOptions("fournisseur", {"ordering": ["nom", "pk"], "verbose_name": "fournisseur"}),
        migrations.AlterField("fournisseur", "nom", models.CharField("Nom de la société", max_length=180, unique=True)),
        migrations.AlterField("fournisseur", "nom_contact", models.CharField("Nom du contact", max_length=180, blank=True)),
        migrations.AddField("fournisseur", "adresse", models.TextField(blank=True)),
        migrations.AddField("fournisseur", "ancien_prestataire_id", models.PositiveBigIntegerField(null=True, unique=True, editable=False)),
        migrations.AddField("fournisseur", "historique_fusion", models.JSONField(default=dict, blank=True, editable=False)),
        migrations.AddField("maintenancepurchaseorder", "partenaire", models.ForeignKey(
            "inventory.fournisseur", models.PROTECT, related_name="commandes_materiel", null=True, blank=True)),
        migrations.RunPython(fusionner),
        migrations.RemoveField("maintenancepurchaseorder", "prestataire"),
        migrations.RenameField("maintenancepurchaseorder", "partenaire", "prestataire"),
    ]
