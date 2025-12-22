from django.contrib.gis.db import models
from django.contrib.gis.geos import Polygon
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone


class TelepacParcelle(models.Model):
    """Modèle pour les données télépac (ground truth)"""
    code_parcelle = models.CharField(max_length=50, unique=True)
    annee = models.IntegerField()
    code_culture = models.CharField(max_length=10)
    libelle_culture = models.CharField(max_length=200)
    surface = models.FloatField()
    geometry = models.PolygonField(srid=4326)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'telepac_parcelles'
        indexes = [
            models.Index(fields=['annee']),
            models.Index(fields=['code_culture']),
        ]

    def __str__(self):
        return f"{self.code_parcelle} - {self.annee} - {self.libelle_culture}"


class ZoneAnalyse(models.Model):
    """Zone dessinée par l'utilisateur pour l'analyse"""
    nom = models.CharField(max_length=200, blank=True)
    geometry = models.PolygonField(srid=4326)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'zones_analyse'
        ordering = ['-created_at']

    def __str__(self):
        return f"Zone {self.id} - {self.nom or 'Sans nom'}"


class AnalyseCulture(models.Model):
    """Résultats d'analyse de culture pour une parcelle télépac"""
    parcelle = models.ForeignKey(TelepacParcelle, on_delete=models.CASCADE, related_name='analyses', null=True, blank=True)
    zone = models.ForeignKey(ZoneAnalyse, on_delete=models.CASCADE, related_name='analyses_parcelles', null=True, blank=True, help_text="Zone qui a permis de trouver cette parcelle")
    annee = models.IntegerField()
    code_culture = models.CharField(max_length=10, null=True, blank=True)
    libelle_culture = models.CharField(max_length=200, null=True, blank=True)
    confiance = models.FloatField(null=True, blank=True)
    donnees_sentinel = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'analyses_culture'
        unique_together = [['parcelle', 'annee']]
        ordering = ['-annee']

    def __str__(self):
        parcelle_info = self.parcelle.code_parcelle if self.parcelle else 'N/A'
        return f"Analyse {parcelle_info} - {self.annee} - {self.libelle_culture or 'Non identifié'}"


class BandeSentinel(models.Model):
    """Bande spectrale Sentinel Hub téléchargée pour une analyse"""
    analyse = models.ForeignKey(AnalyseCulture, on_delete=models.CASCADE, related_name='bandes')
    
    date_debut = models.DateField()
    date_fin = models.DateField()
    
    # Nom de la bande (B01, B02, B03, etc.)
    nom_bande = models.CharField(max_length=10, help_text="Nom de la bande (B01, B02, B03, etc.)")
    resolution = models.IntegerField(default=10, help_text="Résolution en mètres")
    
    fichier = models.FileField(upload_to='bandes_sentinel/', null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True, help_text="Métadonnées de la bande (bbox, dimensions, etc.)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'bandes_sentinel'
        # Permettre plusieurs bandes pour la même période
        unique_together = [['analyse', 'date_debut', 'date_fin', 'nom_bande', 'resolution']]
        ordering = ['-date_debut', 'nom_bande']

    def __str__(self):
        return f"Bande {self.nom_bande} - Analyse {self.analyse.id} - {self.date_debut} à {self.date_fin} ({self.resolution}m)"


# Nettoyage des fichiers sur disque quand une bande est supprimée
@receiver(post_delete, sender=BandeSentinel)
def supprimer_fichier_bande(sender, instance, **kwargs):
    """
    Supprime le fichier associé dans le stockage lorsque l'enregistrement est supprimé.
    Cela inclut les cas où une zone est supprimée (cascade sur analyses -> bandes).
    """
    if instance.fichier:
        instance.fichier.delete(save=False)


class IndiceSentinel(models.Model):
    """Indices phénologiques et agronomiques calculés à partir des bandes Sentinel"""
    analyse = models.ForeignKey(AnalyseCulture, on_delete=models.CASCADE, related_name='indices')
    
    date_debut = models.DateField()
    date_fin = models.DateField()
    resolution = models.IntegerField(default=10, help_text="Résolution en mètres")
    
    # Fichier TIFF multi-bandes contenant tous les indices calculés
    fichier = models.FileField(upload_to='indices_sentinel/', null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True, help_text="Métadonnées des indices (liste des indices, statistiques, etc.)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'indices_sentinel'
        unique_together = [['analyse', 'date_debut', 'date_fin', 'resolution']]
        ordering = ['-date_debut']

    def __str__(self):
        return f"Indices - Analyse {self.analyse.id} - {self.date_debut} à {self.date_fin} ({self.resolution}m)"


# Nettoyage des fichiers sur disque quand un indice est supprimé
@receiver(post_delete, sender=IndiceSentinel)
def supprimer_fichier_indice(sender, instance, **kwargs):
    """
    Supprime le fichier associé dans le stockage lorsque l'enregistrement est supprimé.
    """
    if instance.fichier:
        instance.fichier.delete(save=False)


def current_year():
    """Return the current year for defaults."""
    return timezone.now().year


class ApplicationSettings(models.Model):
    """Singleton model to store global settings such as the reference year."""

    reference_year = models.PositiveIntegerField(
        default=current_year,
        help_text="Année de référence utilisée pour calculer les périodes par défaut"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Paramètres applicatifs"
        verbose_name_plural = "Paramètres applicatifs"

    def __str__(self):
        return f"Paramètres (année de référence {self.reference_year})"

    @classmethod
    def get_solo(cls):
        """Ensure a single row is always available."""
        obj, _ = cls.objects.get_or_create(pk=1, defaults={"reference_year": current_year()})
        return obj

