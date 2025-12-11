from django.contrib.gis import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.contrib import messages
from django.contrib.admin.utils import quote

from .models import ApplicationSettings, TelepacParcelle, ZoneAnalyse, AnalyseCulture, BandeSentinel, Campagne
from .services import CultureIdentificationService
from .utils import get_years_window


class AnalyseCultureInline(admin.TabularInline):
    """Inline pour afficher les analyses des parcelles dans la zone"""
    model = AnalyseCulture
    extra = 0
    readonly_fields = ['created_at', 'parcelle']
    fields = ['parcelle', 'annee', 'libelle_culture', 'code_culture', 'confiance', 'created_at']
    can_delete = True
    fk_name = 'zone'


@admin.register(TelepacParcelle)
class TelepacParcelleAdmin(admin.GISModelAdmin):
    """Admin pour les parcelles télépac (RPG)"""
    list_display = [
        'code_parcelle', 
        'annee', 
        'libelle_culture', 
        'code_culture',
        'surface_ha',
        'created_at',
        'updated_at'
    ]
    list_filter = [
        'annee',
        'code_culture',
        'libelle_culture',
        'created_at'
    ]
    search_fields = [
        'code_parcelle',
        'libelle_culture',
        'code_culture'
    ]
    readonly_fields = ['created_at', 'updated_at', 'surface_ha_display']
    list_per_page = 100  # Limiter le nombre d'éléments par page pour éviter TooManyFieldsSent
    fieldsets = (
        ('Informations de base', {
            'fields': ('code_parcelle', 'annee')
        }),
        ('Culture', {
            'fields': ('code_culture', 'libelle_culture', 'surface_ha_display')
        }),
        ('Géométrie', {
            'fields': ('geometry',)
        }),
        ('Métadonnées', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    ordering = ['-annee', 'code_parcelle']
    
    def surface_ha(self, obj):
        """Affiche la surface en hectares"""
        if obj.surface:
            return f"{obj.surface:.2f} ha"
        return "-"
    surface_ha.short_description = "Surface (ha)"
    
    def surface_ha_display(self, obj):
        """Affiche la surface en hectares (readonly)"""
        return self.surface_ha(obj)
    surface_ha_display.short_description = "Surface (ha)"


@admin.register(ApplicationSettings)
class ApplicationSettingsAdmin(admin.ModelAdmin):
    """Paramètres globaux (année de référence)."""

    list_display = ['reference_year', 'updated_at']
    readonly_fields = ['updated_at']
    fieldsets = (
        (None, {
            'fields': ('reference_year',)
        }),
        ('Métadonnées', {
            'fields': ('updated_at',),
            'classes': ('collapse',)
        }),
    )

    def has_add_permission(self, request):
        # Empêcher plusieurs enregistrements : un seul jeu de paramètres
        if ApplicationSettings.objects.exists():
            return False
        return super().has_add_permission(request)


@admin.register(ZoneAnalyse)
class ZoneAnalyseAdmin(admin.GISModelAdmin):
    """Admin pour les zones d'analyse"""
    list_display = [
        'id',
        'nom',
        'nb_analyses',
        'derniere_analyse',
        'created_at',
        'updated_at'
    ]
    list_filter = [
        'created_at',
        'updated_at'
    ]
    search_fields = ['nom']
    readonly_fields = ['created_at', 'updated_at', 'nb_analyses_display', 'liste_analyses']
    fieldsets = (
        ('Informations', {
            'fields': ('nom',)
        }),
        ('Géométrie', {
            'fields': ('geometry',)
        }),
        ('Analyses', {
            'fields': ('nb_analyses_display', 'liste_analyses'),
            'classes': ('collapse',)
        }),
        ('Métadonnées', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    inlines = [AnalyseCultureInline]
    date_hierarchy = 'created_at'
    ordering = ['-created_at']
    actions = ['analyser_zones']
    
    def analyser_zones(self, request, queryset):
        """Action pour analyser les parcelles dans les zones sélectionnées"""
        service = CultureIdentificationService()
        annees = get_years_window()
        total_analyses = 0
        
        for zone in queryset:
            for annee in annees:
                try:
                    analyses = service.analyser_zone(zone, annee, force=False, utiliser_api=True)
                    total_analyses += len(analyses)
                except Exception as e:
                    self.message_user(
                        request,
                        f"Erreur lors de l'analyse de la zone {zone.id} pour {annee}: {str(e)}",
                        level=messages.ERROR
                    )
        
        self.message_user(
            request,
            f"Analyse terminée : {total_analyses} analyses de parcelles créées pour {queryset.count()} zone(s).",
            level=messages.SUCCESS
        )
    analyser_zones.short_description = "Analyser les parcelles dans les zones sélectionnées (années par défaut)"
    
    def nb_analyses(self, obj):
        """Nombre d'analyses de parcelles pour cette zone"""
        return obj.analyses_parcelles.count()
    nb_analyses.short_description = "Analyses"
    
    def nb_analyses_display(self, obj):
        """Affiche le nombre d'analyses (readonly)"""
        return self.nb_analyses(obj)
    nb_analyses_display.short_description = "Nombre d'analyses"
    
    def derniere_analyse(self, obj):
        """Affiche la date de la dernière analyse"""
        derniere = obj.analyses_parcelles.order_by('-annee').first()
        if derniere:
            return f"{derniere.annee}: {derniere.parcelle.code_parcelle if derniere.parcelle else 'N/A'}"
        return "Aucune"
    derniere_analyse.short_description = "Dernière analyse"
    
    def liste_analyses(self, obj):
        """Affiche la liste des analyses"""
        analyses = obj.analyses_parcelles.select_related('parcelle').order_by('-annee')
        if not analyses.exists():
            return "Aucune analyse"
        
        html = "<ul>"
        for analyse in analyses:
            parcelle_info = analyse.parcelle.code_parcelle if analyse.parcelle else "N/A"
            confiance = f" ({analyse.confiance*100:.1f}%)" if analyse.confiance else ""
            html += f"<li><strong>{analyse.annee}</strong> - Parcelle {parcelle_info}: {analyse.libelle_culture or 'Non identifié'}{confiance}</li>"
        html += "</ul>"
        return mark_safe(html)
    liste_analyses.short_description = "Liste des analyses"


@admin.register(AnalyseCulture)
class AnalyseCultureAdmin(admin.ModelAdmin):
    """Admin pour les analyses de culture"""
    list_display = [
        'id',
        'parcelle_link',
        'zone_link',
        'annee',
        'libelle_culture',
        'code_culture',
        'confiance_pourcent',
        'created_at'
    ]
    list_filter = [
        'annee',
        'code_culture',
        'libelle_culture',
        'created_at',
        'zone',
        'parcelle'
    ]
    search_fields = [
        'libelle_culture',
        'code_culture',
        'zone__nom',
        'parcelle__code_parcelle'
    ]
    readonly_fields = [
        'created_at',
        'parcelle_link',
        'zone_link',
        'confiance_pourcent_display',
        'donnees_sentinel_display'
    ]
    fieldsets = (
        ('Parcelle analysée', {
            'fields': ('parcelle_link', 'parcelle')
        }),
        ('Zone source', {
            'fields': ('zone_link', 'zone')
        }),
        ('Période', {
            'fields': ('annee',)
        }),
        ('Résultats', {
            'fields': (
                'libelle_culture',
                'code_culture',
                'confiance_pourcent_display'
            )
        }),
        ('Données Sentinel', {
            'fields': ('donnees_sentinel_display', 'donnees_sentinel'),
            'classes': ('collapse',)
        }),
        ('Métadonnées', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    ordering = ['-annee', '-created_at']
    raw_id_fields = ['parcelle', 'zone']
    
    def parcelle_link(self, obj):
        """Lien vers la parcelle"""
        if obj.parcelle:
            url = reverse('admin:api_telepacparcelle_change', args=[obj.parcelle.pk])
            return format_html('<a href="{}">{}</a>', url, str(obj.parcelle))
        return "-"
    parcelle_link.short_description = "Parcelle"
    
    def zone_link(self, obj):
        """Lien vers la zone"""
        if obj.zone:
            url = reverse('admin:api_zoneanalyse_change', args=[obj.zone.pk])
            return format_html('<a href="{}">{}</a>', url, str(obj.zone))
        return "-"
    zone_link.short_description = "Zone"
    
    def confiance_pourcent(self, obj):
        """Affiche la confiance en pourcentage"""
        if obj.confiance is not None:
            return f"{obj.confiance * 100:.1f}%"
        return "-"
    confiance_pourcent.short_description = "Confiance"
    
    def confiance_pourcent_display(self, obj):
        """Affiche la confiance en pourcentage (readonly)"""
        return self.confiance_pourcent(obj)
    confiance_pourcent_display.short_description = "Confiance"
    
    def donnees_sentinel_display(self, obj):
        """Affiche les données Sentinel de manière lisible"""
        if not obj.donnees_sentinel:
            return "Aucune donnée"
        
        html = "<pre style='max-height: 200px; overflow: auto;'>"
        import json
        html += json.dumps(obj.donnees_sentinel, indent=2, ensure_ascii=False)
        html += "</pre>"
        return mark_safe(html)
    donnees_sentinel_display.short_description = "Données Sentinel (aperçu)"


@admin.register(BandeSentinel)
class BandeSentinelAdmin(admin.ModelAdmin):
    """Admin pour les bandes Sentinel Hub"""
    list_display = [
        'id',
        'analyse_link',
        'nom_bande',
        'date_debut',
        'date_fin',
        'resolution',
        'fichier_link',
        'created_at'
    ]
    list_filter = [
        'nom_bande',
        'date_debut',
        'date_fin',
        'resolution',
        'created_at',
        'analyse'
    ]
    search_fields = [
        'analyse__parcelle__code_parcelle',
        'analyse__libelle_culture'
    ]
    readonly_fields = [
        'created_at',
        'analyse_link',
        'fichier_link',
        'metadata_display'
    ]
    fieldsets = (
        ('Analyse associée', {
            'fields': ('analyse_link', 'analyse')
        }),
        ('Période', {
            'fields': ('date_debut', 'date_fin')
        }),
        ('Bande', {
            'fields': ('nom_bande', 'resolution')
        }),
        ('Fichier', {
            'fields': ('fichier_link', 'fichier')
        }),
        ('Métadonnées', {
            'fields': ('metadata_display', 'metadata'),
            'classes': ('collapse',)
        }),
        ('Dates', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    ordering = ['-date_debut', '-created_at']
    raw_id_fields = ['analyse']
    
    def analyse_link(self, obj):
        """Lien vers l'analyse"""
        if obj.analyse:
            # Construire l'URL de manière fiable en utilisant le modèle directement
            # Django génère les URLs admin comme: /admin/<app_label>/<model_name>/<id>/change/
            model = AnalyseCulture
            app_label = model._meta.app_label
            model_name = model._meta.model_name
            url = f"/admin/{app_label}/{model_name}/{obj.analyse.pk}/change/"
            return format_html('<a href="{}">{}</a>', url, str(obj.analyse))
        return "-"
    analyse_link.short_description = "Analyse"
    
    def fichier_link(self, obj):
        """Lien vers le fichier"""
        if obj.fichier:
            return format_html('<a href="{}" target="_blank">Télécharger</a>', obj.fichier.url)
        return "-"
    fichier_link.short_description = "Fichier"
    
    def metadata_display(self, obj):
        """Affiche les métadonnées de manière lisible"""
        if not obj.metadata:
            return "Aucune métadonnée"
        
        html = "<pre style='max-height: 200px; overflow: auto;'>"
        import json
        html += json.dumps(obj.metadata, indent=2, ensure_ascii=False)
        html += "</pre>"
        return mark_safe(html)
    metadata_display.short_description = "Métadonnées (aperçu)"


@admin.register(Campagne)
class CampagneAdmin(admin.ModelAdmin):
    """Admin pour les campagnes agricoles"""
    list_display = [
        'code_culture',
        'libelle_culture',
        'periode_semis',
        'periode_recolte',
        'created_at',
        'updated_at'
    ]
    list_filter = [
        'created_at',
        'updated_at'
    ]
    search_fields = [
        'code_culture',
        'libelle_culture'
    ]
    readonly_fields = ['created_at', 'updated_at']
    fieldsets = (
        ('Culture', {
            'fields': ('code_culture', 'libelle_culture')
        }),
        ('Période de semis', {
            'fields': ('date_semis_debut', 'date_semis_fin')
        }),
        ('Période de récolte', {
            'fields': ('date_recolte_debut', 'date_recolte_fin')
        }),
        ('Métadonnées', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    ordering = ['code_culture']
    
    def periode_semis(self, obj):
        """Affiche la période de semis"""
        return f"{obj.date_semis_debut.strftime('%d/%m')} - {obj.date_semis_fin.strftime('%d/%m')}"
    periode_semis.short_description = "Période de semis"
    
    def periode_recolte(self, obj):
        """Affiche la période de récolte"""
        return f"{obj.date_recolte_debut.strftime('%d/%m')} - {obj.date_recolte_fin.strftime('%d/%m')}"
    periode_recolte.short_description = "Période de récolte"

