#!/usr/bin/env python
"""
Script pour débugger les problèmes de décalage entre bbox de zone et parcelles
Vérifie si les parcelles sont bien dans le bbox téléchargé
"""
import os
import sys
import django
import argparse
from pathlib import Path

# Ajouter le répertoire parent au path
sys.path.insert(0, str(Path(__file__).parent.parent))

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import ZoneAnalyse, TelepacParcelle
from api.services import TileDownloadService
from django.conf import settings
import rasterio


def main():
    parser = argparse.ArgumentParser(description='Debug bbox mismatch zone/parcelles')
    parser.add_argument('--zone-id', type=int, required=True, help='ID de la zone')
    parser.add_argument('--annee', type=int, required=True, help='Année d\'analyse')
    parser.add_argument('--tuile-path', type=str, help='Chemin du TIFF de la tuile (optionnel)')
    args = parser.parse_args()
    
    try:
        zone = ZoneAnalyse.objects.get(pk=args.zone_id)
    except ZoneAnalyse.DoesNotExist:
        print(f"❌ Zone {args.zone_id} introuvable")
        return
    
    print(f"=== Debug Bbox Mismatch ===\n")
    print(f"Zone ID: {zone.id}")
    print(f"Zone nom: {zone.nom}")
    print(f"Année: {args.annee}\n")
    
    # Bbox de la zone
    if not zone.geometry:
        print("❌ Zone sans géométrie")
        return
    
    zone_extent = zone.geometry.extent  # [minx, miny, maxx, maxy]
    print(f"📍 Zone bbox (SRID {zone.geometry.srid}):")
    print(f"   minx={zone_extent[0]:.6f}, miny={zone_extent[1]:.6f}")
    print(f"   maxx={zone_extent[2]:.6f}, maxy={zone_extent[3]:.6f}")
    print(f"   Largeur: {zone_extent[2] - zone_extent[0]:.6f}°")
    print(f"   Hauteur: {zone_extent[3] - zone_extent[1]:.6f}°\n")
    
    # Buffer de la zone
    from api.services import _buffer_bbox_coords
    buffer_m = getattr(settings, 'SENTINEL_ZONE_BUFFER_METERS', 30)
    zone_bbox_buffered = _buffer_bbox_coords(list(zone_extent), buffer_m=buffer_m)
    print(f"📍 Zone bbox avec buffer ({buffer_m}m):")
    print(f"   minx={zone_bbox_buffered[0]:.6f}, miny={zone_bbox_buffered[1]:.6f}")
    print(f"   maxx={zone_bbox_buffered[2]:.6f}, maxy={zone_bbox_buffered[3]:.6f}\n")
    
    # Trouver les parcelles dans la zone
    from api.services import TelepacService
    telepac_service = TelepacService()
    parcelles = telepac_service.chercher_parcelles(zone, args.annee, utiliser_api=False)
    
    print(f"📦 Parcelles trouvées: {len(parcelles)}\n")
    
    if not parcelles:
        print("⚠️ Aucune parcelle trouvée")
        return
    
    # Bbox des parcelles
    parcelles_extents = []
    parcelles_outside = []
    for parcelle in parcelles:
        if parcelle.geometry:
            extent = parcelle.geometry.extent
            parcelles_extents.append(extent)
            
            # Vérifier si la parcelle est dans le bbox de la zone (avec buffer)
            minx, miny, maxx, maxy = extent
            if (minx < zone_bbox_buffered[0] or maxx > zone_bbox_buffered[2] or
                miny < zone_bbox_buffered[1] or maxy > zone_bbox_buffered[3]):
                parcelles_outside.append({
                    'id': parcelle.id,
                    'code': parcelle.code_parcelle,
                    'extent': extent
                })
    
    if parcelles_extents:
        parcelles_bbox = [
            min(e[0] for e in parcelles_extents),
            min(e[1] for e in parcelles_extents),
            max(e[2] for e in parcelles_extents),
            max(e[3] for e in parcelles_extents)
        ]
        
        print(f"📍 Parcelles bbox global:")
        print(f"   minx={parcelles_bbox[0]:.6f}, miny={parcelles_bbox[1]:.6f}")
        print(f"   maxx={parcelles_bbox[2]:.6f}, maxy={parcelles_bbox[3]:.6f}")
        print(f"   Largeur: {parcelles_bbox[2] - parcelles_bbox[0]:.6f}°")
        print(f"   Hauteur: {parcelles_bbox[3] - parcelles_bbox[1]:.6f}°\n")
        
        # Comparer avec zone bbox
        print(f"📊 Comparaison:")
        print(f"   Zone bbox:     [{zone_bbox_buffered[0]:.6f}, {zone_bbox_buffered[1]:.6f}, {zone_bbox_buffered[2]:.6f}, {zone_bbox_buffered[3]:.6f}]")
        print(f"   Parcelles bbox: [{parcelles_bbox[0]:.6f}, {parcelles_bbox[1]:.6f}, {parcelles_bbox[2]:.6f}, {parcelles_bbox[3]:.6f}]")
        
        # Calculer les décalages
        decalage_x_min = parcelles_bbox[0] - zone_bbox_buffered[0]
        decalage_x_max = parcelles_bbox[2] - zone_bbox_buffered[2]
        decalage_y_min = parcelles_bbox[1] - zone_bbox_buffered[1]
        decalage_y_max = parcelles_bbox[3] - zone_bbox_buffered[3]
        
        print(f"\n   Décalages:")
        print(f"   X min: {decalage_x_min:.6f}° ({decalage_x_min * 111320:.1f}m)")
        print(f"   X max: {decalage_x_max:.6f}° ({decalage_x_max * 111320:.1f}m)")
        print(f"   Y min: {decalage_y_min:.6f}° ({decalage_y_min * 111320:.1f}m)")
        print(f"   Y max: {decalage_y_max:.6f}° ({decalage_y_max * 111320:.1f}m)\n")
        
        if parcelles_outside:
            print(f"⚠️ {len(parcelles_outside)} parcelle(s) en dehors du bbox de la zone (avec buffer {buffer_m}m):")
            for p in parcelles_outside[:5]:  # Limiter à 5 pour la lisibilité
                print(f"   - {p['code']} (ID {p['id']}): bbox={p['extent']}")
            if len(parcelles_outside) > 5:
                print(f"   ... et {len(parcelles_outside) - 5} autre(s)")
    
    # Vérifier le bbox de la tuile téléchargée si fournie
    if args.tuile_path and os.path.exists(args.tuile_path):
        print(f"\n=== Vérification tuile téléchargée ===\n")
        print(f"Tuile path: {args.tuile_path}\n")
        
        with rasterio.open(args.tuile_path) as src:
            raster_bounds = src.bounds  # (minx, miny, maxx, maxy)
            print(f"📍 Raster bbox (CRS {src.crs}):")
            print(f"   minx={raster_bounds[0]:.6f}, miny={raster_bounds[1]:.6f}")
            print(f"   maxx={raster_bounds[2]:.6f}, maxy={raster_bounds[3]:.6f}\n")
            
            # Comparer avec zone et parcelles
            print(f"📊 Comparaison raster vs zone:")
            print(f"   Zone bbox:     [{zone_bbox_buffered[0]:.6f}, {zone_bbox_buffered[1]:.6f}, {zone_bbox_buffered[2]:.6f}, {zone_bbox_buffered[3]:.6f}]")
            print(f"   Raster bbox:   [{raster_bounds[0]:.6f}, {raster_bounds[1]:.6f}, {raster_bounds[2]:.6f}, {raster_bounds[3]:.6f}]")
            
            decalage_raster_x_min = raster_bounds[0] - zone_bbox_buffered[0]
            decalage_raster_x_max = raster_bounds[2] - zone_bbox_buffered[2]
            decalage_raster_y_min = raster_bounds[1] - zone_bbox_buffered[1]
            decalage_raster_y_max = raster_bounds[3] - zone_bbox_buffered[3]
            
            print(f"\n   Décalages raster vs zone:")
            print(f"   X min: {decalage_raster_x_min:.6f}° ({decalage_raster_x_min * 111320:.1f}m)")
            print(f"   X max: {decalage_raster_x_max:.6f}° ({decalage_raster_x_max * 111320:.1f}m)")
            print(f"   Y min: {decalage_raster_y_min:.6f}° ({decalage_raster_y_min * 111320:.1f}m)")
            print(f"   Y max: {decalage_raster_y_max:.6f}° ({decalage_raster_y_max * 111320:.1f}m)\n")
            
            if parcelles_extents:
                print(f"📊 Comparaison raster vs parcelles:")
                print(f"   Parcelles bbox: [{parcelles_bbox[0]:.6f}, {parcelles_bbox[1]:.6f}, {parcelles_bbox[2]:.6f}, {parcelles_bbox[3]:.6f}]")
                print(f"   Raster bbox:   [{raster_bounds[0]:.6f}, {raster_bounds[1]:.6f}, {raster_bounds[2]:.6f}, {raster_bounds[3]:.6f}]")
                
                # Vérifier si les parcelles sont dans le raster
                parcelles_in_raster = 0
                parcelles_out_raster = []
                for parcelle in parcelles:
                    if parcelle.geometry:
                        extent = parcelle.geometry.extent
                        minx, miny, maxx, maxy = extent
                        if (minx >= raster_bounds[0] and maxx <= raster_bounds[2] and
                            miny >= raster_bounds[1] and maxy <= raster_bounds[3]):
                            parcelles_in_raster += 1
                        else:
                            parcelles_out_raster.append({
                                'id': parcelle.id,
                                'code': parcelle.code_parcelle,
                                'extent': extent
                            })
                
                print(f"\n   Parcelles dans raster: {parcelles_in_raster}/{len(parcelles)}")
                if parcelles_out_raster:
                    print(f"   ⚠️ {len(parcelles_out_raster)} parcelle(s) en dehors du raster:")
                    for p in parcelles_out_raster[:5]:
                        print(f"      - {p['code']} (ID {p['id']}): bbox={p['extent']}")
                    if len(parcelles_out_raster) > 5:
                        print(f"      ... et {len(parcelles_out_raster) - 5} autre(s)")
    
    # Vérifier les tuiles calculées
    print(f"\n=== Tuiles calculées ===\n")
    tile_service = TileDownloadService()
    tiles = tile_service.decouper_region_en_tuiles(zone.geometry, args.annee, parcelles=parcelles)
    
    print(f"Tuiles trouvées: {len(tiles)}\n")
    for tile in tiles:
        tile_id = tile.get('tile_id')
        bbox = tile.get('bbox')
        print(f"Tuile {tile_id}:")
        if bbox:
            print(f"   bbox: [{bbox[0]:.6f}, {bbox[1]:.6f}, {bbox[2]:.6f}, {bbox[3]:.6f}]")
        print(f"   dates: {len(tile.get('dates', []))} image(s)\n")


if __name__ == '__main__':
    main()

