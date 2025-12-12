from django.contrib.gis.db import models
from django.contrib.gis.geos import Polygon
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone
from django.core.files import File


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
    # Stockage de la progression des analyses par année
    # Format: {annee: {'etape': 'nom_etape', 'parcelles_traitees': [id1, id2, ...], 'parcelles_total': N}}
    analyse_progress = models.JSONField(default=dict, blank=True, help_text="Progression des analyses par année")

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


class TuileZone(models.Model):
    """
    Tuile complète Sentinel Hub téléchargée pour une zone, une date et une bande.
    Optimisation pour éviter la duplication de données entre parcelles.
    Les parcelles sont découpées à la demande depuis ces tuiles complètes.
    """
    zone = models.ForeignKey(ZoneAnalyse, on_delete=models.CASCADE, related_name='tuiles')
    annee = models.IntegerField(help_text="Année de la tuile")
    date_debut = models.DateField(help_text="Date de début de la période d'acquisition")
    date_fin = models.DateField(help_text="Date de fin de la période d'acquisition")
    
    # Nom de la bande (B02, B03, B04, etc.) ou 'CLP', 'SCL'
    nom_bande = models.CharField(max_length=10, help_text="Nom de la bande (B02, B03, B04, etc.)")
    resolution = models.IntegerField(default=10, help_text="Résolution en mètres")
    
    fichier = models.FileField(upload_to='tuiles_zone/', null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True, help_text="Métadonnées de la tuile (bbox, dimensions, etc.)")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tuiles_zone'
        # Une seule tuile par zone/date/bande/résolution
        unique_together = [['zone', 'annee', 'date_debut', 'date_fin', 'nom_bande', 'resolution']]
        indexes = [
            models.Index(fields=['zone', 'annee', 'date_debut']),
            models.Index(fields=['zone', 'nom_bande', 'resolution']),
        ]
        ordering = ['-date_debut', 'nom_bande']

    def __str__(self):
        return f"Tuile {self.nom_bande} - Zone {self.zone.id} - {self.date_debut} ({self.resolution}m)"


class BandeSentinel(models.Model):
    """Bande spectrale Sentinel Hub téléchargée pour une analyse"""
    analyse = models.ForeignKey(AnalyseCulture, on_delete=models.CASCADE, related_name='bandes')
    
    date_debut = models.DateField()
    date_fin = models.DateField()
    
    # Nom de la bande (B01, B02, B03, etc.)
    nom_bande = models.CharField(max_length=10, help_text="Nom de la bande (B01, B02, B03, etc.)")
    resolution = models.IntegerField(default=10, help_text="Résolution en mètres")
    
    fichier = models.FileField(upload_to='bandes_sentinel/', null=True, blank=True, 
                                help_text="Fichier PNG individuel (rétrocompatibilité)")
    # Support TIFF multi-bandes optimisé
    fichier_tiff = models.FileField(upload_to='bandes_sentinel/', null=True, blank=True,
                                     help_text="Fichier TIFF multi-bandes contenant toutes les bandes")
    bande_index = models.IntegerField(null=True, blank=True,
                                      help_text="Index de la bande dans le TIFF multi-bandes (0-based)")
    metadata = models.JSONField(default=dict, blank=True, help_text="Métadonnées de la bande (bbox, dimensions, tiff_file_path, bandes_in_tiff, etc.)")
    created_at = models.DateTimeField(auto_now_add=True)
    
    # Référence optionnelle vers la tuile complète si cette bande en provient
    tuile_zone = models.ForeignKey('TuileZone', on_delete=models.SET_NULL, null=True, blank=True, 
                                    related_name='bandes_parcelles', 
                                    help_text="Tuile complète depuis laquelle cette bande a été découpée")

    class Meta:
        db_table = 'bandes_sentinel'
        # Permettre plusieurs bandes pour la même période
        unique_together = [['analyse', 'date_debut', 'date_fin', 'nom_bande', 'resolution']]
        ordering = ['-date_debut', 'nom_bande']

    def __str__(self):
        return f"Bande {self.nom_bande} - Analyse {self.analyse.id} - {self.date_debut} à {self.date_fin} ({self.resolution}m)"


# --- Nettoyage et prévention des contraintes FK ---

# Supprimer les fichiers associés quand une tuile zone est supprimée
@receiver(post_delete, sender=TuileZone)
def supprimer_fichier_tuile_zone(sender, instance, **kwargs):
    """
    Supprime le fichier associé dans le stockage lorsque l'enregistrement est supprimé.
    """
    if instance.fichier:
        instance.fichier.delete(save=False)


# Supprimer les fichiers associés quand une bande est supprimée
@receiver(post_delete, sender=BandeSentinel)
def supprimer_fichier_bande(sender, instance, **kwargs):
    """
    Supprime le fichier associé dans le stockage lorsque l'enregistrement est supprimé.
    Cela inclut les cas où une zone est supprimée (cascade sur analyses -> bandes).
    """
    if instance.fichier:
        instance.fichier.delete(save=False)


@receiver(post_delete, sender=AnalyseCulture)
def supprimer_bandes_et_dossiers_analyse(sender, instance, **kwargs):
    """
    Supprime les bandes associées et le dossier de bandes d'une analyse supprimée.
    - Supprime explicitement les bandes pour éviter toute contrainte FK résiduelle
    - Supprime le dossier {code_parcelle}_{annee} dans bandes_sentinel/
    """
    import os
    import shutil
    from django.conf import settings
    
    # 1. Supprimer les bandes associées (sécurité supplémentaire pour contraintes FK)
    try:
        instance.bandes.all().delete()
    except Exception:
        # Ne pas bloquer la suppression en cas d'erreur
        pass
    
    # 2. Supprimer le dossier de bandes associé
    try:
        if instance.parcelle and instance.parcelle.code_parcelle:
            code_parcelle = instance.parcelle.code_parcelle
            annee = instance.annee
            dossier_analyse = os.path.join(
                settings.MEDIA_ROOT, 
                'bandes_sentinel', 
                f"{code_parcelle}_{annee}"
            )
            
            if os.path.exists(dossier_analyse) and os.path.isdir(dossier_analyse):
                try:
                    shutil.rmtree(dossier_analyse)
                    print(f"✅ Dossier analyse supprimé: {dossier_analyse}")
                except Exception as e:
                    print(f"⚠️ Erreur lors de la suppression du dossier {dossier_analyse}: {e}")
    except Exception as e:
        print(f"⚠️ Erreur lors de la suppression du dossier de l'analyse {instance.id}: {e}")


@receiver(post_delete, sender=TelepacParcelle)
def supprimer_dossiers_parcelle(sender, instance, **kwargs):
    """
    Supprime tous les dossiers de bandes associés à une parcelle supprimée.
    Format des dossiers: {code_parcelle}_{annee}
    """
    import os
    import shutil
    from django.conf import settings
    
    try:
        code_parcelle = instance.code_parcelle
        bandes_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel')
        
        if not os.path.exists(bandes_dir):
            return
        
        # Chercher tous les dossiers qui commencent par {code_parcelle}_
        for item in os.listdir(bandes_dir):
            item_path = os.path.join(bandes_dir, item)
            if os.path.isdir(item_path) and item.startswith(f"{code_parcelle}_"):
                try:
                    shutil.rmtree(item_path)
                    print(f"✅ Dossier parcelle supprimé: {item_path}")
                except Exception as e:
                    print(f"⚠️ Erreur lors de la suppression du dossier {item_path}: {e}")
    except Exception as e:
        print(f"⚠️ Erreur lors de la suppression des dossiers de la parcelle {instance.code_parcelle}: {e}")


@receiver(post_delete, sender=ZoneAnalyse)
def supprimer_dossiers_zone(sender, instance, **kwargs):
    """
    Supprime les dossiers temporaires associés à une zone supprimée.
    Format des dossiers temporaires: zone_{zone.id}_{annee}_temp
    """
    import os
    import shutil
    from django.conf import settings
    
    try:
        zone_id = instance.id
        bandes_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel')
        
        if not os.path.exists(bandes_dir):
            return
        
        # Chercher tous les dossiers temporaires qui commencent par zone_{zone_id}_
        for item in os.listdir(bandes_dir):
            item_path = os.path.join(bandes_dir, item)
            if os.path.isdir(item_path) and item.startswith(f"zone_{zone_id}_") and item.endswith("_temp"):
                try:
                    shutil.rmtree(item_path)
                    print(f"✅ Dossier temporaire zone supprimé: {item_path}")
                except Exception as e:
                    print(f"⚠️ Erreur lors de la suppression du dossier temporaire {item_path}: {e}")
    except Exception as e:
        print(f"⚠️ Erreur lors de la suppression des dossiers de la zone {instance.id}: {e}")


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


class Campagne(models.Model):
    """Campagne agricole définie par un type de culture avec ses dates de semis et récolte"""
    
    code_culture = models.CharField(
        max_length=10, 
        unique=True,
        help_text="Code de la culture (ex: BTH, MIS, COLZ)"
    )
    libelle_culture = models.CharField(
        max_length=200,
        help_text="Libellé de la culture pour référence"
    )
    
    # Dates de semis
    date_semis_debut = models.DateField(
        help_text="Date approximative de début de semis"
    )
    date_semis_fin = models.DateField(
        help_text="Date approximative de fin de semis"
    )
    
    # Dates de récolte
    date_recolte_debut = models.DateField(
        help_text="Date approximative de début de récolte"
    )
    date_recolte_fin = models.DateField(
        help_text="Date approximative de fin de récolte"
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'campagnes'
        verbose_name = "Campagne"
        verbose_name_plural = "Campagnes"
        ordering = ['code_culture']

    def __str__(self):
        return f"{self.libelle_culture} ({self.code_culture})"

