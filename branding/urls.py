from django.urls import path

from . import views

urlpatterns = [
    path('', views.DevisListView.as_view(), name='branding_devis_list'),
    path('devis/nouveau/', views.DevisSaveView.as_view(), name='branding_devis_create'),
    path('devis/<int:pk>/', views.DevisDetailView.as_view(), name='branding_devis_detail'),
    path('devis/<int:pk>/modifier/', views.DevisSaveView.as_view(), name='branding_devis_edit'),
    path('devis/<int:pk>/statut/', views.DevisStatutView.as_view(), name='branding_devis_statut'),
    path('devis/<int:pk>/dupliquer/', views.DevisDuplicateView.as_view(), name='branding_devis_duplicate'),
    path('devis/<int:pk>/supprimer/', views.DevisDeleteView.as_view(), name='branding_devis_delete'),
    path('devis/<int:pk>/apercu/', views.DemandeApercuView.as_view(), name='branding_apercu'),
    path('devis/<int:pk>/pdf/', views.DevisPdfView.as_view(), name='branding_devis_pdf'),
]
