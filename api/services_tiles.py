"""
Service unifié pour la gestion des tuiles Sentinel.

Centralise toute la logique de recherche, téléchargement et gestion des métadonnées des tuiles.
Remplace les duplications de code dans tasks.py et views.py.
"""
import os
import glob
import re
from dataclasses import dataclass
from typing import List, Dict, Optional, Tuple
from datetime import date, datetime
from django.conf import settings
from django.contrib.gis.geos import GEOSGeometry
from .models import TelepacParcelle, ZoneAnalyse
from .services import TileDownloadService, SentinelHubService


@dataclass
class TileMetadata:
    """Métadonnées normalisées d'une tuile Sentinel"""
    tile_id: str
    annee: int
    date: date
    resolution: int
    tuile_path: str
    bbox: Optional[List[float]] = None
    
    def __post_init__(self):
        """Valide et normalise les données"""
        if isinstance(self.date, str):
            self.date = datetime.strptime(self.date, '%Y-%m-%d').date()


class TileService:
    """
    Service unifié pour la gestion des tuiles Sentinel.
    
    Centralise :
    - La recherche de tuiles (remplace toutes les duplications)
    - La gestion standardisée des chemins
    - Le mapping parcelle->tuile
    - Les métadonnées normalisées
    """
    
    def __init__(self):
        self.download_service = TileDownloadService()
        self.sentinel_service = SentinelHubService()
        self._base_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel')
    
    def get_tile_path(self, tile_id: str, annee: int, tile_date, resolution: int = 10) -> Optional[str]:
        """
        Retourne le chemin d'une tuile selon une stratégie standardisée.
        
        Stratégie :
        1. Chercher dans 10m/ (où sont stockées toutes les tuiles)
        2. Fallback vers {resolution}m/ si pas trouvé
        
        Args:
            tile_id: Identifiant MGRS de la tuile
            annee: Année d'analyse
            tile_date: Date de l'image (date, datetime ou str)
            resolution: Résolution en mètres (10, 20, ou 60)
        
        Returns:
            Chemin du fichier TIFF ou None si non trouvé
        """
        from datetime import date as date_class
        if isinstance(tile_date, date_class):
            date_str = tile_date.strftime('%Y-%m-%d')
        elif isinstance(tile_date, datetime):
            date_str = tile_date.strftime('%Y-%m-%d')
        else:
            date_str = str(tile_date)
        
        # Stratégie 1 : Chercher dans 10m/ (où sont stockées toutes les tuiles)
        save_dir_10m = os.path.join(self._base_dir, tile_id, str(annee), '10m')
        pattern_10m = os.path.join(save_dir_10m, f"toutes_bandes_*{date_str}*.tif")
        existing_tiffs = glob.glob(pattern_10m)
        
        if existing_tiffs:
            # Trier par date de modification (plus récent en premier)
            existing_tiffs.sort(key=os.path.getmtime, reverse=True)
            return existing_tiffs[0]
        
        # Stratégie 2 : Fallback vers {resolution}m/
        save_dir_res = os.path.join(self._base_dir, tile_id, str(annee), f'{resolution}m')
        pattern_res = os.path.join(save_dir_res, f"toutes_bandes_{resolution}m_*{date_str}*.tif")
        existing_tiffs = glob.glob(pattern_res)
        
        if existing_tiffs:
            existing_tiffs.sort(key=os.path.getmtime, reverse=True)
            return existing_tiffs[0]
        
        return None
    
    def find_tiles_for_zone(self, zone: ZoneAnalyse, annee: int, resolution: int = 10, 
                           parcelles: Optional[List[TelepacParcelle]] = None, 
                           only_existing: bool = False) -> List[TileMetadata]:
        """
        Trouve toutes les tuiles nécessaires pour une zone.
        
        Args:
            zone: ZoneAnalyse
            annee: Année d'analyse
            resolution: Résolution en mètres
            parcelles: Liste de parcelles (optionnel, pour calculer le bbox)
            only_existing: Si True, retourne uniquement les tuiles avec fichiers existants
        
        Returns:
            Liste de TileMetadata avec toutes les tuiles nécessaires (ou seulement existantes si only_existing=True)
        """
        # Si les parcelles ne sont pas fournies, les récupérer depuis la DB
        if parcelles is None:
            parcelles = list(TelepacParcelle.objects.filter(
                geometry__intersects=zone.geometry,
                annee=annee
            ))
        
        # Utiliser le service existant pour découper la région en tuiles
        try:
            tiles_data = self.download_service.decouper_region_en_tuiles(
                zone.geometry,
                annee,
                parcelles=parcelles
            )
        except Exception as e:
            print(f"⚠ Erreur dans decouper_region_en_tuiles: {e}")
            return []
        
        if not tiles_data:
            print(f"⚠ Aucune tuile retournée par decouper_region_en_tuiles pour la zone {zone.id}")
            return []
        
        # Convertir en TileMetadata
        tiles_metadata = []
        for tile_data in tiles_data:
            tile_id = tile_data.get('tile_id')
            if not tile_id:
                print(f"⚠ Tuile sans tile_id ignorée: {tile_data}")
                continue
            
            dates_disponibles = tile_data.get('dates', [])
            if not dates_disponibles:
                print(f"⚠ Tuile {tile_id} sans dates disponibles")
                continue
            
            # Pour chaque date disponible, créer les métadonnées
            for tile_date_raw in dates_disponibles:
                # Convertir la date si nécessaire
                tile_date = None
                if isinstance(tile_date_raw, date):
                    tile_date = tile_date_raw
                elif isinstance(tile_date_raw, str):
                    # Essayer plusieurs formats de date
                    for fmt in ['%Y-%m-%d', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S']:
                        try:
                            tile_date = datetime.strptime(tile_date_raw.split('T')[0], '%Y-%m-%d').date()
                            break
                        except:
                            continue
                
                if not tile_date:
                    print(f"⚠ Impossible de convertir la date {tile_date_raw} pour la tuile {tile_id}")
                    continue
                
                # Si only_existing=True, vérifier que le fichier existe
                tuile_path = None
                if only_existing:
                    tuile_path = self.get_tile_path(tile_id, annee, tile_date, resolution)
                    if not tuile_path:
                        continue  # Sauter cette tuile si le fichier n'existe pas
                # Sinon, tuile_path sera None et download_missing_tiles() téléchargera la tuile
                
                tiles_metadata.append(TileMetadata(
                    tile_id=tile_id,
                    annee=annee,
                    date=tile_date,
                    resolution=resolution,
                    tuile_path=tuile_path or '',  # Chemin existant ou vide (sera rempli après téléchargement)
                    bbox=tile_data.get('bbox')
                ))
        
        print(f"✅ {len(tiles_metadata)} tuile(s) trouvée(s) pour la zone {zone.id} (only_existing={only_existing})")
        return tiles_metadata
    
    def find_tiles_for_parcelle(self, parcelle: TelepacParcelle, annee: int, 
                                resolution: int = 10) -> List[TileMetadata]:
        """
        Trouve toutes les tuiles qui couvrent une parcelle.
        
        Args:
            parcelle: TelepacParcelle
            annee: Année d'analyse
            resolution: Résolution en mètres
        
        Returns:
            Liste de TileMetadata pour cette parcelle
        """
        # Grouper les parcelles par tuile (cette méthode gère déjà une seule parcelle)
        parcelles_par_tuile = self.download_service.grouper_parcelles_par_tuile(
            [parcelle],
            annee
        )
        
        tiles_metadata = []
        for tile_id in parcelles_par_tuile.keys():
            # Chercher tous les fichiers TIFF pour cette tuile et cette année
            # Utiliser get_tile_path avec une date de référence, puis chercher toutes les dates
            save_dir_10m = os.path.join(self._base_dir, tile_id, str(annee), '10m')
            pattern = os.path.join(save_dir_10m, f"toutes_bandes_*.tif")
            tuile_files = glob.glob(pattern)
            
            # Fallback vers {resolution}m/
            if not tuile_files:
                save_dir_res = os.path.join(self._base_dir, tile_id, str(annee), f'{resolution}m')
                pattern = os.path.join(save_dir_res, f"toutes_bandes_{resolution}m_*.tif")
                tuile_files = glob.glob(pattern)
            
            # Extraire les dates depuis les noms de fichiers
            for tuile_file in tuile_files:
                date_match = re.search(r'(\d{4}-\d{2}-\d{2})', os.path.basename(tuile_file))
                if date_match:
                    try:
                        tile_date = datetime.strptime(date_match.group(1), '%Y-%m-%d').date()
                        tiles_metadata.append(TileMetadata(
                            tile_id=tile_id,
                            annee=annee,
                            date=tile_date,
                            resolution=resolution,
                            tuile_path=tuile_file
                        ))
                    except ValueError:
                        continue
        
        return tiles_metadata
    
    def group_parcelles_by_tile(self, parcelles: List[TelepacParcelle], 
                                annee: int) -> Dict[str, List[TelepacParcelle]]:
        """
        Groupe les parcelles par tuile Sentinel MGRS.
        
        Args:
            parcelles: Liste de TelepacParcelle
            annee: Année d'analyse
        
        Returns:
            Dictionnaire {tile_id: [parcelles]}
        """
        return self.download_service.grouper_parcelles_par_tuile(parcelles, annee)
    
    def get_tile_metadata(self, tuile_path: str) -> Optional[TileMetadata]:
        """
        Extrait les métadonnées d'une tuile depuis son chemin.
        
        Args:
            tuile_path: Chemin du fichier TIFF
        
        Returns:
            TileMetadata ou None si le chemin est invalide
        """
        if not os.path.exists(tuile_path):
            return None
        
        # Extraire tile_id, annee, date depuis le chemin
        # Format attendu: .../tiles_sentinel/{tile_id}/{annee}/{resolution}m/toutes_bandes_*{date}*.tif
        parts = tuile_path.split(os.sep)
        
        try:
            idx = parts.index('tiles_sentinel')
            if idx + 1 >= len(parts):
                return None
            
            tile_id = parts[idx + 1]
            annee = int(parts[idx + 2])
            
            # Extraire la résolution depuis le dossier ou le nom de fichier
            resolution = 10  # Par défaut
            if idx + 3 < len(parts):
                res_dir = parts[idx + 3]
                if res_dir.endswith('m'):
                    try:
                        resolution = int(res_dir[:-1])
                    except ValueError:
                        pass
            
            # Extraire la date depuis le nom de fichier
            date_match = re.search(r'(\d{4}-\d{2}-\d{2})', os.path.basename(tuile_path))
            if date_match:
                tile_date = datetime.strptime(date_match.group(1), '%Y-%m-%d').date()
            else:
                # Utiliser la date de modification comme fallback
                tile_date = date.fromtimestamp(os.path.getmtime(tuile_path))
            
            return TileMetadata(
                tile_id=tile_id,
                annee=annee,
                date=tile_date,
                resolution=resolution,
                tuile_path=tuile_path
            )
        except (ValueError, IndexError):
            return None
    
    def download_missing_tiles(self, tiles_metadata: List[TileMetadata], 
                              resolution: int = 10) -> List[TileMetadata]:
        """
        Télécharge les tuiles manquantes depuis une liste de métadonnées.
        
        Args:
            tiles_metadata: Liste de TileMetadata (peut contenir des tuiles déjà téléchargées)
            resolution: Résolution en mètres
        
        Returns:
            Liste de TileMetadata pour les tuiles téléchargées (nouvelles ou existantes)
        """
        downloaded = []
        
        # Grouper par tile_id pour éviter les téléchargements multiples
        tiles_by_id = {}
        for tile_meta in tiles_metadata:
            if tile_meta.tile_id not in tiles_by_id:
                tiles_by_id[tile_meta.tile_id] = []
            tiles_by_id[tile_meta.tile_id].append(tile_meta)
        
        print(f"📦 {len(tiles_by_id)} tuile(s) unique(s) à traiter")
        
        for tile_id, tiles_list in tiles_by_id.items():
            if not tiles_list:
                continue
            
            # Récupérer le bbox depuis la première tuile de la liste
            bbox = tiles_list[0].bbox
            annee = tiles_list[0].annee
            
            if not bbox:
                print(f"⚠ Tuile {tile_id} sans bbox, impossible de télécharger")
                continue
            
            # Vérifier quelles tuiles existent déjà et lesquelles manquent
            existing_tiles = []
            missing_dates = []
            
            for tile_meta in tiles_list:
                # Vérifier si le fichier existe déjà
                tuile_path = self.get_tile_path(
                    tile_meta.tile_id,
                    tile_meta.annee,
                    tile_meta.date,
                    resolution
                )
                if tuile_path and os.path.exists(tuile_path):
                    # Le fichier existe, utiliser le chemin réel
                    tile_meta.tuile_path = tuile_path
                    existing_tiles.append(tile_meta)
                    print(f"✅ Tuile {tile_id} pour {tile_meta.date} existe déjà: {tuile_path}")
                else:
                    # Le fichier n'existe pas, ajouter à la liste des dates à télécharger
                    missing_dates.append(tile_meta.date)
            
            downloaded.extend(existing_tiles)
            
            # Télécharger les dates manquantes
            if missing_dates:
                print(f"📥 Téléchargement de {len(missing_dates)} date(s) pour la tuile {tile_id}")
                # Télécharger via le service existant
                try:
                    result = self.download_service.telecharger_tuile_complete(
                        tile_id=tile_id,
                        annee=annee,
                        resolution=resolution,
                        bbox_override=bbox,
                        dates_disponibles=missing_dates
                    )
                    
                    # Convertir les résultats en TileMetadata
                    if result:
                        for tuile_info in result:
                            # telecharger_tuile_complete retourne une liste de dicts avec 'date' et 'tuile_path'
                            tile_date = tuile_info.get('date')
                            tuile_path = tuile_info.get('tuile_path')
                            
                            if tile_date and tuile_path:
                                # Convertir la date si nécessaire
                                if isinstance(tile_date, str):
                                    try:
                                        tile_date = datetime.strptime(tile_date.split('T')[0], '%Y-%m-%d').date()
                                    except:
                                        print(f"⚠ Impossible de convertir la date {tile_date}")
                                        continue
                                elif isinstance(tile_date, datetime):
                                    tile_date = tile_date.date()
                                
                                downloaded.append(TileMetadata(
                                    tile_id=tile_id,
                                    annee=annee,
                                    date=tile_date,
                                    resolution=resolution,
                                    tuile_path=tuile_path,
                                    bbox=bbox
                                ))
                                print(f"✅ Tuile {tile_id} téléchargée pour {tile_date}: {tuile_path}")
                    else:
                        print(f"⚠ Aucun résultat de téléchargement pour la tuile {tile_id}")
                except Exception as e:
                    print(f"❌ Erreur lors du téléchargement de la tuile {tile_id}: {e}")
                    import traceback
                    traceback.print_exc()
        
        print(f"✅ Total: {len(downloaded)} tuile(s) disponible(s) (existantes + téléchargées)")
        return downloaded

