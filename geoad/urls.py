from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView
from core.media_views import protected_media
from inventory.confrere_views import ValidationConfrereView

urlpatterns = [
    path('confrere/validation/<uuid:token>/', ValidationConfrereView.as_view(), name='confrere_validation'),
    path('protected-media/<path:media_path>', protected_media, name='protected_media'),
    path('favicon.ico', RedirectView.as_view(url=settings.STATIC_URL + 'img/logo.png', permanent=True)),
    path('gestion/admin/', admin.site.urls),
    path('gestion/integrations/dolibarr/', include('integrations.urls')),
    path('gestion/accounts/', include('accounts.urls')),
    path('gestion/inventory/', include('inventory.urls')),
    path('gestion/campaigns/', include('campaigns.urls')),
    path('gestion/exploitations/', include('campaigns.exploitation_urls')),
    path(
        'gestion/dossiers/',
        RedirectView.as_view(url='/gestion/exploitations/', permanent=True, query_string=True),
    ),
    path(
        'gestion/dossiers/<path:remaining>',
        RedirectView.as_view(url='/gestion/exploitations/%(remaining)s', permanent=True, query_string=True),
    ),
    path('gestion/piges/', include('piges.urls')),
    path('gestion/planning/', include('planning.urls')),
    path('gestion/reports/', include('reports.urls')),
    path('gestion/branding/', include('branding.urls')),
    path('', include('portail.urls')),
    path('gestion/', include('inventory.urls_map')),   # carte = page principale
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler403 = 'core.error_views.permission_denied'
handler404 = 'core.error_views.page_not_found'
handler500 = 'core.error_views.server_error'
