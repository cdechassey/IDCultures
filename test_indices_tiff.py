"""
Script de test pour vérifier le stockage et le chargement des indices depuis les fichiers TIFF
"""
import os
import sys
import django
from pathlib import Path

# Configuration Django
sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.contrib.gis.geos import Polygon
from api.models import ZoneAnalyse, AnalyseCulture, IndiceSentinel, BandeSentinel
from api.services import CultureIdentificationService
from ml.data.dataset_hf import load_tiff_multiband
from ml.utils.agronomic_indices import calculate_all_indices, normalize_indices_for_model, get_default_indices_list
import numpy as np
from datetime import date
import rasterio


def creer_zone_test():
    """Crée une petite zone de test (environ 1km x 1km)"""
    # Zone de test dans le sud de la France (région agricole)
    # Coordonnées approximatives : 43.5°N, 1.5°E (Toulouse)
    minx, miny = 1.4, 43.4
    maxx, maxy = 1.5, 43.5
    
    # Créer un polygone simple
    coords = [
        (minx, miny),
        (maxx, miny),
        (maxx, maxy),
        (minx, maxy),
        (minx, miny)
    ]
    
    geometry = Polygon(coords, srid=4326)
    
    zone, created = ZoneAnalyse.objects.get_or_create(
        nom="Zone test indices TIFF",
        defaults={'geometry': geometry}
    )
    
    if created:
        print(f"✅ Zone de test créée: {zone.id}")
    else:
        print(f"✅ Zone de test existante: {zone.id}")
        zone.geometry = geometry
        zone.save()
    
    return zone


def test_telechargement_indices(zone, annee=2024):
    """Test le téléchargement et la création des fichiers d'indices"""
    print("\n" + "="*60)
    print("TEST 1: Téléchargement des bandes et création des indices")
    print("="*60)
    
    service = CultureIdentificationService()
    
    # Créer une analyse pour cette zone
    analyse, created = AnalyseCulture.objects.get_or_create(
        zone=zone,
        annee=annee,
        defaults={
            'code_culture': 'TEST',
            'libelle_culture': 'Test indices TIFF'
        }
    )
    
    if created:
        print(f"✅ Analyse créée: {analyse.id}")
    else:
        print(f"✅ Analyse existante: {analyse.id}")
    
    # Télécharger les bandes (cela devrait aussi créer les indices)
    print(f"\n📥 Téléchargement des bandes pour l'année {annee}...")
    bandes = service.telecharger_bandes_analyse(
        analyse,
        resolution=10
    )
    
    print(f"✅ {len(bandes)} bande(s) téléchargée(s)")
    
    # Vérifier que les indices ont été créés
    indices = IndiceSentinel.objects.filter(analyse=analyse)
    print(f"\n📊 Vérification des indices créés:")
    print(f"   - Nombre d'enregistrements IndiceSentinel: {indices.count()}")
    
    if indices.count() > 0:
        for indice in indices:
            print(f"   - Indice {indice.id}: {indice.date_debut} ({indice.resolution}m)")
            if indice.fichier:
                file_path = indice.fichier.path if hasattr(indice.fichier, 'path') else None
                if file_path and os.path.exists(file_path):
                    file_size = os.path.getsize(file_path) / (1024 * 1024)  # MB
                    print(f"     Fichier: {os.path.basename(file_path)} ({file_size:.2f} MB)")
                    
                    # Vérifier le contenu du TIFF
                    try:
                        with rasterio.open(file_path) as src:
                            num_bands = src.count
                            print(f"     Nombre de bandes d'indices: {num_bands}")
                            
                            # Afficher les descriptions des bandes
                            descriptions = src.descriptions
                            if descriptions:
                                indices_names = [desc for desc in descriptions if desc]
                                print(f"     Indices: {', '.join(indices_names[:5])}{'...' if len(indices_names) > 5 else ''}")
                    except Exception as e:
                        print(f"     ⚠️ Erreur lors de la lecture du TIFF: {e}")
                else:
                    print(f"     ⚠️ Fichier non trouvé")
            else:
                print(f"     ⚠️ Pas de fichier associé")
        
        return True
    else:
        print("   ⚠️ Aucun indice créé")
        return False


def test_chargement_indices(analyse):
    """Test le chargement des indices depuis les fichiers TIFF"""
    print("\n" + "="*60)
    print("TEST 2: Chargement des indices depuis les TIFF")
    print("="*60)
    
    indices = IndiceSentinel.objects.filter(analyse=analyse)
    
    if indices.count() == 0:
        print("⚠️ Aucun indice disponible pour le test")
        return False
    
    indice = indices.first()
    file_path = indice.fichier.path if hasattr(indice.fichier, 'path') else None
    
    if not file_path or not os.path.exists(file_path):
        print("⚠️ Fichier d'indices non trouvé")
        return False
    
    print(f"📂 Chargement du fichier: {os.path.basename(file_path)}")
    
    # Charger les indices depuis le TIFF
    indices_data = load_tiff_multiband(file_path, target_size=(224, 224))
    
    if not indices_data:
        print("⚠️ Échec du chargement des indices")
        return False
    
    print(f"✅ {len(indices_data)} indice(s) chargé(s)")
    
    # Afficher les indices disponibles
    indices_names = sorted(indices_data.keys())
    print(f"\n📋 Indices disponibles:")
    for idx_name in indices_names:
        idx_array = indices_data[idx_name]
        print(f"   - {idx_name}: shape={idx_array.shape}, min={idx_array.min():.4f}, max={idx_array.max():.4f}, mean={idx_array.mean():.4f}")
    
    # Vérifier que les indices attendus sont présents
    expected_indices = get_default_indices_list()
    missing = [idx for idx in expected_indices if idx not in indices_data]
    
    if missing:
        print(f"\n⚠️ Indices manquants: {', '.join(missing)}")
    else:
        print(f"\n✅ Tous les indices attendus sont présents")
    
    return True


def test_comparaison_indices(analyse):
    """Compare les indices calculés vs ceux chargés depuis le TIFF"""
    print("\n" + "="*60)
    print("TEST 3: Comparaison indices calculés vs chargés")
    print("="*60)
    
    # Récupérer une date avec des bandes disponibles
    bandes = BandeSentinel.objects.filter(analyse=analyse).order_by('date_debut')
    
    if bandes.count() == 0:
        print("⚠️ Aucune bande disponible pour la comparaison")
        return False
    
    # Prendre la première date
    first_bande = bandes.first()
    date_test = first_bande.date_debut
    resolution = first_bande.resolution
    
    print(f"📅 Date de test: {date_test} (résolution: {resolution}m)")
    
    # Charger les bandes pour cette date
    bandes_dict = {}
    for band_name in ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']:
        bande = bandes.filter(nom_bande=band_name, date_debut=date_test).first()
        if bande and bande.fichier:
            try:
                file_path = bande.fichier.path
                # Chercher le TIFF multi-bandes
                if file_path.endswith('.tif') and 'toutes_bandes' in os.path.basename(file_path):
                    tiff_data = load_tiff_multiband(file_path, target_size=(224, 224))
                    if tiff_data and band_name in tiff_data:
                        bandes_dict[band_name] = tiff_data[band_name]
            except:
                pass
    
    if len(bandes_dict) < 2:
        print("⚠️ Pas assez de bandes pour calculer les indices")
        return False
    
    print(f"✅ {len(bandes_dict)} bande(s) chargée(s)")
    
    # Calculer les indices
    print("\n🔢 Calcul des indices à partir des bandes...")
    indices_calcules = calculate_all_indices(bandes_dict)
    indices_calcules_norm = normalize_indices_for_model(indices_calcules)
    
    # Charger les indices depuis le TIFF
    indice_tiff = IndiceSentinel.objects.filter(
        analyse=analyse,
        date_debut=date_test,
        resolution=resolution
    ).first()
    
    if not indice_tiff or not indice_tiff.fichier:
        print("⚠️ Fichier d'indices non trouvé pour cette date")
        return False
    
    file_path = indice_tiff.fichier.path
    print(f"📂 Chargement des indices depuis: {os.path.basename(file_path)}")
    indices_charges = load_tiff_multiband(file_path, target_size=(224, 224))
    
    if not indices_charges:
        print("⚠️ Échec du chargement des indices")
        return False
    
    # Normaliser les indices chargés
    indices_charges_norm = normalize_indices_for_model(indices_charges)
    
    # Comparer les indices
    print("\n📊 Comparaison des indices:")
    print(f"{'Indice':<15} {'Calculé':<10} {'Chargé':<10} {'Différence':<12} {'Status'}")
    print("-" * 60)
    
    all_match = True
    for idx_name in sorted(set(list(indices_calcules_norm.keys()) + list(indices_charges_norm.keys()))):
        if idx_name in indices_calcules_norm and idx_name in indices_charges_norm:
            calc = indices_calcules_norm[idx_name]
            load = indices_charges_norm[idx_name]
            
            # Calculer la différence moyenne
            diff = np.abs(calc - load).mean()
            
            # Tolérance pour les erreurs d'arrondi
            tolerance = 0.01
            match = diff < tolerance
            
            status = "✅" if match else "⚠️"
            if not match:
                all_match = False
            
            print(f"{idx_name:<15} {calc.mean():>8.4f}  {load.mean():>8.4f}  {diff:>10.6f}  {status}")
        elif idx_name in indices_calcules_norm:
            print(f"{idx_name:<15} {'OUI':<10} {'NON':<10} {'-':<12} ⚠️")
            all_match = False
        else:
            print(f"{idx_name:<15} {'NON':<10} {'OUI':<10} {'-':<12} ⚠️")
            all_match = False
    
    if all_match:
        print("\n✅ Tous les indices correspondent (différence < 0.01)")
    else:
        print("\n⚠️ Certains indices ne correspondent pas")
    
    return all_match


def main():
    """Fonction principale de test"""
    print("="*60)
    print("TEST DU SYSTÈME DE STOCKAGE DES INDICES EN TIFF")
    print("="*60)
    
    # Créer une zone de test
    zone = creer_zone_test()
    
    # Test 1: Téléchargement
    success1 = test_telechargement_indices(zone, annee=2024)
    
    if not success1:
        print("\n❌ Échec du test de téléchargement")
        return
    
    # Récupérer l'analyse
    analyse = AnalyseCulture.objects.filter(zone=zone, annee=2024).first()
    
    if not analyse:
        print("\n❌ Analyse non trouvée")
        return
    
    # Test 2: Chargement
    success2 = test_chargement_indices(analyse)
    
    # Test 3: Comparaison
    success3 = test_comparaison_indices(analyse)
    
    # Résumé
    print("\n" + "="*60)
    print("RÉSUMÉ DES TESTS")
    print("="*60)
    print(f"Test 1 (Téléchargement): {'✅ PASS' if success1 else '❌ FAIL'}")
    print(f"Test 2 (Chargement):     {'✅ PASS' if success2 else '❌ FAIL'}")
    print(f"Test 3 (Comparaison):     {'✅ PASS' if success3 else '❌ FAIL'}")
    
    if success1 and success2 and success3:
        print("\n🎉 Tous les tests sont passés avec succès!")
    else:
        print("\n⚠️ Certains tests ont échoué")


if __name__ == '__main__':
    main()


