#!/usr/bin/env python
"""
Script de debug pour tester le découpage d'une parcelle depuis les tuiles complètes.
Utilise une parcelle problématique identifiée dans les logs.
"""
import os
import sys
import django

# Configuration Django
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import TelepacParcelle, ZoneAnalyse, TuileZone, AnalyseCulture
from api.services import CultureIdentificationService
import traceback

def debug_decoupage_parcelle(zone_id, parcelle_code=None, annee=2024):
    """
    Debug le découpage d'une parcelle depuis les tuiles complètes.
    
    Args:
        zone_id: ID de la zone
        parcelle_code: Code de la parcelle (optionnel, prend la première si None)
        annee: Année d'analyse
    """
    print("=" * 80)
    print("DEBUG: Découpage de parcelle depuis tuiles complètes")
    print("=" * 80)
    
    # Récupérer la zone
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        print(f"✅ Zone trouvée: {zone.id} - {zone.nom or 'Sans nom'}")
    except ZoneAnalyse.DoesNotExist:
        print(f"❌ Zone {zone_id} introuvable")
        return
    
    # Récupérer les parcelles de la zone
    parcelles = TelepacParcelle.objects.filter(
        annee=annee,
        geometry__intersects=zone.geometry
    )
    
    if not parcelles.exists():
        print(f"❌ Aucune parcelle trouvée pour la zone {zone_id} et l'année {annee}")
        return
    
    print(f"📦 {parcelles.count()} parcelle(s) trouvée(s)")
    
    # Sélectionner la parcelle
    if parcelle_code:
        parcelle = parcelles.filter(code_parcelle=parcelle_code).first()
        if not parcelle:
            print(f"❌ Parcelle {parcelle_code} introuvable dans la zone {zone_id}")
            return
    else:
        # Prendre la première parcelle
        parcelle = parcelles.first()
        print(f"📌 Utilisation de la première parcelle: {parcelle.code_parcelle}")
    
    print(f"\n{'='*80}")
    print(f"Parcelle sélectionnée: {parcelle.code_parcelle}")
    print(f"  Année: {parcelle.annee}")
    print(f"  Culture: {parcelle.libelle_culture}")
    print(f"  Surface: {parcelle.surface} ha")
    if parcelle.geometry:
        bounds = parcelle.geometry.extent
        print(f"  Bounds: ({bounds[0]:.6f}, {bounds[1]:.6f}, {bounds[2]:.6f}, {bounds[3]:.6f})")
    print(f"{'='*80}\n")
    
    # Vérifier les tuiles complètes disponibles
    tuiles = TuileZone.objects.filter(
        zone=zone,
        annee=annee,
        resolution=10
    )
    
    if not tuiles.exists():
        print(f"❌ Aucune tuile complète trouvée pour la zone {zone.id}, année {annee}")
        return
    
    print(f"📦 {tuiles.count()} tuile(s) complète(s) trouvée(s)")
    
    # Afficher les détails des premières tuiles
    print("\nDétails des premières tuiles:")
    for tuile in tuiles[:5]:
        print(f"  - {tuile.nom_bande} ({tuile.date_debut}): ", end="")
        if tuile.fichier:
            print(f"✅ Fichier: {tuile.fichier.name}")
            if os.path.exists(tuile.fichier.path):
                print(f"     Existe: Oui")
                # Vérifier le format
                import rasterio
                try:
                    with rasterio.open(tuile.fichier.path) as src:
                        print(f"     Format: TIFF multi-bandes ({src.count} bande(s))")
                        print(f"     Dimensions: {src.width}x{src.height}")
                        print(f"     Bounds: {src.bounds}")
                        if src.descriptions:
                            print(f"     Descriptions: {src.descriptions[:3]}...")
                except Exception as e:
                    print(f"     Erreur lecture: {e}")
            else:
                print(f"     Existe: ❌ NON")
        else:
            print("❌ Pas de fichier")
    
    print(f"\n{'='*80}")
    print("Début du découpage...")
    print(f"{'='*80}\n")
    
    # Créer ou récupérer l'analyse
    analyse, created = AnalyseCulture.objects.get_or_create(
        parcelle=parcelle,
        annee=annee,
        defaults={'zone': zone}
    )
    
    if created:
        print(f"✅ Analyse créée: {analyse.id}")
    else:
        print(f"✅ Analyse existante: {analyse.id}")
    
    # Lancer le découpage
    service = CultureIdentificationService()
    
    try:
        bandes_crees = service.decouper_parcelle_depuis_tuiles(
            parcelle=parcelle,
            zone=zone,
            annee=annee,
            resolution=10,
            force=True  # Forcer le redécoupage pour le debug
        )
        
        print(f"\n{'='*80}")
        print(f"✅ Découpage terminé: {bandes_crees} bande(s) créée(s)")
        print(f"{'='*80}\n")
        
        # Vérifier les bandes créées
        bandes = analyse.bandes.all()
        print(f"📊 Bandes associées à l'analyse: {bandes.count()}")
        
        for bande in bandes[:10]:
            print(f"  - {bande.nom_bande} ({bande.date_debut}): ", end="")
            if bande.fichier:
                print(f"✅ Fichier: {bande.fichier.name}")
                if os.path.exists(bande.fichier.path):
                    from PIL import Image
                    try:
                        img = Image.open(bande.fichier.path)
                        print(f"     Dimensions: {img.size[0]}x{img.size[1]}")
                        import numpy as np
                        img_array = np.array(img)
                        non_zero = np.sum(img_array > 0)
                        total = img_array.size
                        print(f"     Pixels non-nuls: {non_zero}/{total} ({100*non_zero/total:.1f}%)")
                    except Exception as e:
                        print(f"     Erreur lecture: {e}")
                else:
                    print(f"     ❌ Fichier introuvable")
            elif bande.tuile_zone:
                print(f"📦 Référence tuile: {bande.tuile_zone.id}")
            else:
                print(f"❌ Pas de fichier ni de référence tuile")
        
    except Exception as e:
        print(f"\n❌ ERREUR lors du découpage:")
        print(f"   {e}")
        traceback.print_exc()


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Debug le découpage d\'une parcelle')
    parser.add_argument('zone_id', type=int, help='ID de la zone')
    parser.add_argument('--parcelle', type=str, help='Code de la parcelle (optionnel)')
    parser.add_argument('--annee', type=int, default=2024, help='Année d\'analyse (défaut: 2024)')
    
    args = parser.parse_args()
    
    debug_decoupage_parcelle(
        zone_id=args.zone_id,
        parcelle_code=args.parcelle,
        annee=args.annee
    )



