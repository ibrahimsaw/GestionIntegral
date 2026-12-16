from django.urls import path
from . import views, annuaire, demandes

app_name = "dolibarr"
urlpatterns = [
    path("demandes/<slug:reference>/", demandes.demande_api, name="demande_api"),
    path("annuaire/", annuaire.annuaire, name="annuaire"),
    path("", views.dashboard, name="dashboard"),
    path("test/", views.test_connection, name="test"),
    path("clients/", views.client_list, name="clients"),
    path("clients/<int:remote_id>/", views.client_detail, name="detail"),
    path("clients/<int:remote_id>/appliquer/", views.apply_action, name="apply"),
]
