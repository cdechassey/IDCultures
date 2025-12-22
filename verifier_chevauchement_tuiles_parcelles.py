#!/usr/bin/env python3
"""
Script de diagnostic pour vérifier que les tuiles téléchargées chevauchent bien les parcelles enregistrées.
"""

import os
import sys
import django
from pathlib import Path

# Configuration Django
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

import rasterio
from rasterio.warp import transform_bounds
from django.contrib.gis.geos import Polygon, GEOSGeometry
from django.conf import settings
from api.models import TelepacParcelle
import glob
from collections import defaultdict

def extraire_bbox_tuile(tiff_path):
    """Extrait le bbox (minx, miny, maxx, maxy) d'un fichier TIFF"""
    try:
        with rasterio.open(tiff_path) as src:
            # Obtenir les bounds dans le CRS du raster
            bounds = src.bounds
            crs = src.crs
            
            # Transformer en WGS84 (EPSG:4326) si nécessaire
            if crs and str(crs) != 'EPSG:4326':
                minx, miny, maxx, maxy = transform_bounds(
                    crs, 'EPSG:4326', bounds.left, bounds.bottom, bounds.right, bounds.top
                )
            else:
                minx, miny, maxx, maxy = bounds.left, bounds.bottom, bounds.right, bounds.top
            
            return {
                'minx': minx,
                'miny': miny,
                'maxx': maxx,
                'maxy': maxy,
                'crs': str(crs) if crs else 'unknown'
            }
    except Exception as e:
        print(f"⚠ Erreur lors de la lecture de {tiff_path}: {e}")
        return None

def bbox_to_polygon(bbox):
    """Convertit un bbox en Polygon GEOS"""
    minx, miny, maxx, maxy = bbox['minx'], bbox['miny'], bbox['maxx'], bbox['maxy']
    return Polygon.from_bbox((minx, miny, maxx, maxy))

def verifier_chevauchement():
    """Vérifie le chevauchement entre les tuiles téléchargées et les parcelles"""
    
    # 1. Trouver toutes les tuiles téléchargées
    tiles_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel')
    if not os.path.exists(tiles_dir):
        print(f"❌ Dossier des tuiles introuvable: {tiles_dir}")
        return
    
    # Chercher tous les fichiers TIFF de tuiles
    tiff_pattern = os.path.join(tiles_dir, '**', 'toutes_bandes_*.tif')
    tiff_files = glob.glob(tiff_pattern, recursive=True)
    
    print(f"📁 Tuiles trouvées: {len(tiff_files)}")
    
    if not tiff_files:
        print("⚠ Aucune tuile trouvée")
        return
    
    # 2. Extraire les bbox des tuiles
    tuiles_data = []
    for tiff_path in tiff_files:
        bbox = extraire_bbox_tuile(tiff_path)
        if bbox:
            # Extraire tile_id, année, résolution depuis le chemin
            parts = Path(tiff_path).parts
            tile_id = None
            annee = None
            resolution = None
            
            for i, part in enumerate(parts):
                if part in ['tiles_sentinel'] and i + 1 < len(parts):
                    tile_id = parts[i + 1]
                if part.isdigit() and len(part) == 4:
                    annee = int(part)
                if part.endswith('m') and part[:-1].isdigit():
                    resolution = int(part[:-1])
            
            tuiles_data.append({
                'path': tiff_path,
                'bbox': bbox,
                'tile_id': tile_id,
                'annee': annee,
                'resolution': resolution,
                'polygon': bbox_to_polygon(bbox)
            })
    
    print(f"✅ {len(tuiles_data)} tuiles valides extraites")
    
    # 3. Récupérer toutes les parcelles
    parcelles = TelepacParcelle.objects.all()
    print(f"📊 Parcelles en base: {parcelles.count()}")
    
    if parcelles.count() == 0:
        print("⚠ Aucune parcelle en base de données")
        return
    
    # 4. Vérifier les chevauchements (chaque tuile individuellement)
    resultats = []
    
    parcelles_par_tuile = defaultdict(list)
    tuiles_par_parcelle = defaultdict(list)
    
    for tuile in tuiles_data:
        # Utiliser le nom du fichier comme clé unique
        tuile_filename = os.path.basename(tuile['path'])
        tuile_key = f"{tuile['tile_id']}_{tuile['annee']}_{tuile['resolution']}m_{tuile_filename}"
        
        parcelles_chevauchent = []
        
        for parcelle in parcelles:
            try:
                # Vérifier l'intersection
                if tuile['polygon'].intersects(parcelle.geometry):
                    parcelles_par_tuile[tuile_key].append(parcelle)
                    tuiles_par_parcelle[parcelle.code_parcelle].append(tuile)
                    parcelles_chevauchent.append({
                        'code': parcelle.code_parcelle,
                        'annee': parcelle.annee,
                        'culture': parcelle.libelle_culture
                    })
            except Exception as e:
                print(f"⚠ Erreur lors de la vérification parcelle {parcelle.code_parcelle} / tuile {tuile_key}: {e}")
        
        resultats.append({
            'tuile': tuile,
            'key': tuile_key,
            'parcelles_chevauchent': parcelles_chevauchent
        })
    
    # 5. Afficher les résultats
    print("\n" + "="*80)
    print("RÉSULTATS DU DIAGNOSTIC")
    print("="*80)
    
    # Résumé global
    tuiles_avec_parcelles = sum(1 for r in resultats if r['parcelles_chevauchent'])
    tuiles_sans_parcelles = len(resultats) - tuiles_avec_parcelles
    
    print(f"\n📊 RÉSUMÉ:")
    print(f"   - Total tuiles: {len(resultats)}")
    print(f"   - Tuiles avec chevauchement: {tuiles_avec_parcelles}")
    print(f"   - Tuiles sans chevauchement: {tuiles_sans_parcelles}")
    
    # Afficher seulement les tuiles sans chevauchement (problèmes)
    tuiles_problemes = [r for r in resultats if not r['parcelles_chevauchent']]
    
    if tuiles_problemes:
        print(f"\n❌ TUILES SANS CHEVAUCHEMENT ({len(tuiles_problemes)}):")
        for resultat in tuiles_problemes[:20]:  # Limiter à 20 pour la lisibilité
            tuile = resultat['tuile']
            print(f"   - {os.path.basename(tuile['path'])}")
            print(f"     Tile ID: {tuile['tile_id']}, Année: {tuile['annee']}, Résolution: {tuile['resolution']}m")
            print(f"     Bbox: ({tuile['bbox']['minx']:.6f}, {tuile['bbox']['miny']:.6f}, "
                  f"{tuile['bbox']['maxx']:.6f}, {tuile['bbox']['maxy']:.6f})")
        if len(tuiles_problemes) > 20:
            print(f"   ... et {len(tuiles_problemes) - 20} autres")
    else:
        print(f"\n✅ Toutes les tuiles chevauchent au moins une parcelle!")
    
    # Afficher un échantillon de tuiles avec chevauchement
    tuiles_ok = [r for r in resultats if r['parcelles_chevauchent']]
    if tuiles_ok:
        print(f"\n✅ ÉCHANTILLON DE TUILES AVEC CHEVAUCHEMENT (5 premières):")
        for resultat in tuiles_ok[:5]:
            tuile = resultat['tuile']
            nb_chevauchent = len(resultat['parcelles_chevauchent'])
            print(f"   - {os.path.basename(tuile['path'])}")
            print(f"     Tile ID: {tuile['tile_id']}, Année: {tuile['annee']}, Résolution: {tuile['resolution']}m")
            print(f"     Parcelles qui chevauchent: {nb_chevauchent}")
            for p in resultat['parcelles_chevauchent'][:3]:  # Limiter à 3
                print(f"       • {p['code']} ({p['annee']}): {p['culture']}")
            if nb_chevauchent > 3:
                print(f"       ... et {nb_chevauchent - 3} autres")
    
    # Parcelles sans tuiles
    parcelles_sans_tuiles = []
    for parcelle in parcelles:
        if parcelle.code_parcelle not in tuiles_par_parcelle:
            parcelles_sans_tuiles.append(parcelle)
    
    if parcelles_sans_tuiles:
        print(f"\n⚠ PARCELLES SANS TUILE ({len(parcelles_sans_tuiles)}):")
        for parcelle in parcelles_sans_tuiles[:10]:  # Limiter à 10
            print(f"   - {parcelle.code_parcelle} ({parcelle.annee}): {parcelle.libelle_culture}")
        if len(parcelles_sans_tuiles) > 10:
            print(f"   ... et {len(parcelles_sans_tuiles) - 10} autres")
    
    # Statistiques par tile_id
    print(f"\n📈 STATISTIQUES PAR TILE_ID:")
    stats_tile_id = defaultdict(lambda: {'total': 0, 'avec_parcelles': 0, 'sans_parcelles': 0})
    for resultat in resultats:
        tuile = resultat['tuile']
        tile_id = tuile['tile_id']
        stats_tile_id[tile_id]['total'] += 1
        if resultat['parcelles_chevauchent']:
            stats_tile_id[tile_id]['avec_parcelles'] += 1
        else:
            stats_tile_id[tile_id]['sans_parcelles'] += 1
    
    for tile_id, stats in sorted(stats_tile_id.items()):
        status = "✅" if stats['sans_parcelles'] == 0 else "⚠"
        print(f"   {status} {tile_id}: {stats['avec_parcelles']}/{stats['total']} tuiles avec chevauchement, {stats['sans_parcelles']} sans")
    
    print("\n" + "="*80)

if __name__ == '__main__':
    verifier_chevauchement()

