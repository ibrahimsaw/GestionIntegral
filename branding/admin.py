from django.contrib import admin

from .models import BrandingDevis, BrandingLigne


class LigneInline(admin.TabularInline):
    model = BrandingLigne
    extra = 0


@admin.register(BrandingDevis)
class BrandingDevisAdmin(admin.ModelAdmin):
    list_display = ('reference', 'client', 'statut', 'date_proposition', 'total_ht')
    list_filter = ('statut',)
    search_fields = ('reference', 'reference_client', 'client__nom')
    readonly_fields = ('reference', 'total_ht')
    inlines = [LigneInline]
