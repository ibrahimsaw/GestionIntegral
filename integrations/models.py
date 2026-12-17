from django.conf import settings
from django.db import models


class ClientDolibarr(models.Model):
    """Une liaison explicite, sans remplacement du code CLI/AGE."""
    client = models.OneToOneField(
        "campaigns.Client", on_delete=models.PROTECT, related_name="liaison_dolibarr"
    )
    source = models.CharField(max_length=64, editable=False)
    dolibarr_id = models.PositiveBigIntegerField()
    code_client = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "dolibarr_id"], name="dolibarr_source_tiers_unique"),
            models.CheckConstraint(condition=models.Q(dolibarr_id__gt=0), name="dolibarr_tiers_id_positive"),
        ]
        verbose_name = "Liaison client Dolibarr"
        verbose_name_plural = "Liaisons clients Dolibarr"

    def __str__(self):
        return f"{self.client.reference} ↔ #{self.dolibarr_id}"


class JournalDolibarr(models.Model):
    date = models.DateTimeField(auto_now_add=True, db_index=True)
    utilisateur = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL
    )
    action = models.CharField(max_length=32)
    succes = models.BooleanField()
    dolibarr_id = models.PositiveBigIntegerField(null=True, blank=True)
    client_id_local = models.PositiveBigIntegerField(null=True, blank=True)
    detail = models.CharField(max_length=250, blank=True)

    class Meta:
        ordering = ["-date", "-pk"]
        verbose_name = "Journal Dolibarr"
        verbose_name_plural = "Journal Dolibarr"


class VerrouDolibarr(models.Model):
    """Sérialise les modifications de liaison et imports, y compris SQLite."""
    compteur = models.PositiveBigIntegerField(default=0)


class TiersSynchronise(models.Model):
    source = models.CharField(max_length=64)
    dolibarr_id = models.PositiveBigIntegerField()
    nom = models.TextField()
    code_client = models.TextField(blank=True)
    code_fournisseur = models.TextField(blank=True)
    est_client = models.BooleanField()
    est_fournisseur = models.BooleanField()
    actif = models.BooleanField()
    email = models.TextField(blank=True)
    telephone = models.TextField(blank=True)
    adresse = models.TextField(blank=True)
    ville = models.TextField(blank=True)
    rccm = models.TextField(blank=True)
    ifu = models.TextField(blank=True)
    synchronise_le = models.DateTimeField(auto_now=True)
    fournisseur = models.OneToOneField("inventory.Fournisseur", null=True, blank=True,
                                      on_delete=models.PROTECT, related_name="tiers_dolibarr")

    class Meta:
        ordering = ["nom", "pk"]
        constraints = [models.UniqueConstraint(fields=["source", "dolibarr_id"],
                                                name="annuaire_dolibarr_unique")]
