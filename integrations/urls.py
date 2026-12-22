from django.urls import path
from . import views, fournisseurs, demandes

app_name = "dolibarr"
urlpatterns = [
    path("demandes/<path:reference>/", demandes.demande_api, name="demande_api"),
    path("fournisseurs/", fournisseurs.fournisseur_list, name="fournisseurs"),
    path("fournisseurs/<int:tiers_id>/", fournisseurs.fournisseur_detail, name="fournisseur_detail"),
    path("", views.dashboard, name="dashboard"),
    path("test/", views.test_connection, name="test"),
    path("clients/", views.client_list, name="clients"),
    path("clients/actions/groupes/", views.bulk_apply_action, name="bulk_apply"),
    path("clients/<int:remote_id>/", views.client_detail, name="detail"),
    path("clients/<int:remote_id>/appliquer/", views.apply_action, name="apply"),
]
