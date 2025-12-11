"""
Dataset PyTorch compatible avec Hugging Face pour les données Sentinel-2
"""
import torch
from torch.utils.data import Dataset
import numpy as np
from typing import Dict, List, Optional
from transformers import AutoImageProcessor
from PIL import Image, ImageDraw
import os
import json

# Vérifier si shapely est disponible pour le découpage
try:
    from shapely.geometry import shape
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False


class SentinelDataset(Dataset):
    """
    Dataset PyTorch pour les données Sentinel-2 multi-temporelles
    Compatible avec les trainers Hugging Face
    """
    
    def __init__(
        self,
        parcelles_data: List[Dict],
        num_classes: int,
        label_to_idx: Dict[str, int],
        transform: Optional[callable] = None,
        max_timesteps: Optional[int] = None,
    ):
        """
        Args:
            parcelles_data: Liste de dictionnaires avec:
                - 'bandes': dict avec clés 'B02', 'B03', etc. et valeurs = chemins fichiers
                - 'dates': liste de dates correspondantes
                - 'label': code_culture ou libelle_culture
                - 'parcelle_id': identifiant de la parcelle
            num_classes: Nombre de classes de cultures
            label_to_idx: Mapping label -> index
            transform: Transformations à appliquer (augmentation)
            max_timesteps: Nombre maximum de timesteps à utiliser (None = tous)
        """
        self.parcelles_data = parcelles_data
        self.num_classes = num_classes
        self.label_to_idx = label_to_idx
        self.transform = transform
        self.max_timesteps = max_timesteps
        
    def __len__(self):
        return len(self.parcelles_data)
    
    def _decouper_parcelle_from_tuile(self, image_data, bbox_coords, parcelle_geometry):
        """
        Découpe une parcelle depuis une tuile complète à la volée.
        Utilise la fonction factorisée de services.py pour éviter la duplication de code.
        
        Args:
            image_data: Array numpy de l'image complète
            bbox_coords: Coordonnées du bbox [minx, miny, maxx, maxy]
            parcelle_geometry: Géométrie de la parcelle (GEOSGeometry ou GeoJSON)
        
        Returns:
            Array numpy de l'image découpée ou None en cas d'erreur
        """
        try:
            # Utiliser la fonction factorisée de services.py
            from api.services import SentinelHubService
            sentinel_service = SentinelHubService()
            
            # Convertir la géométrie en GEOSGeometry si nécessaire
            from django.contrib.gis.geos import GEOSGeometry
            if isinstance(parcelle_geometry, GEOSGeometry):
                geom = parcelle_geometry
            elif isinstance(parcelle_geometry, dict):
                geom = GEOSGeometry(json.dumps(parcelle_geometry))
            elif hasattr(parcelle_geometry, 'geojson'):
                geom = parcelle_geometry
            else:
                geom = GEOSGeometry(parcelle_geometry)
            
            # Utiliser la fonction factorisée
            return sentinel_service._decouper_image_parcelle_data(image_data, bbox_coords, geom)
            
        except Exception as e:
            print(f"⚠️ Erreur lors du découpage: {e}")
            return None
    
    def __getitem__(self, idx):
        parcelle = self.parcelles_data[idx]
        
        # Charger les bandes pour tous les timesteps
        bandes_list = []
        dates_list = parcelle.get('dates', [])
        
        # Trier par date
        if dates_list:
            sorted_indices = sorted(range(len(dates_list)), key=lambda i: dates_list[i])
        else:
            sorted_indices = list(range(len(parcelle['bandes'])))
        
        # Limiter le nombre de timesteps si nécessaire
        if self.max_timesteps:
            sorted_indices = sorted_indices[:self.max_timesteps]
        
        for i in sorted_indices:
            timestep_bandes = {}
            for band_name in ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']:
                band_info = parcelle['bandes'].get(band_name, {}).get(i)
                
                if band_info:
                    # Vérifier si c'est une tuile complète ou une bande découpée
                    if isinstance(band_info, dict) and band_info.get('type') == 'tuile_complete':
                        # Découper à la volée depuis la tuile complète
                        try:
                            tuile_path = band_info['path']
                            bbox = band_info.get('bbox')
                            parcelle_geometry = band_info.get('parcelle_geometry')
                            
                            if os.path.exists(tuile_path) and bbox and parcelle_geometry:
                                # Charger la tuile complète
                                img_tuile = Image.open(tuile_path).convert('L')
                                img_array_tuile = np.array(img_tuile, dtype=np.float32)
                                
                                # Découper selon la géométrie de la parcelle
                                img_decoupee = self._decouper_parcelle_from_tuile(
                                    img_array_tuile, bbox, parcelle_geometry
                                )
                                
                                if img_decoupee is not None:
                                    # Redimensionner à 224x224
                                    img_pil = Image.fromarray(img_decoupee.astype(np.uint8))
                                    if img_pil.size != (224, 224):
                                        img_pil = img_pil.resize((224, 224), Image.BILINEAR)
                                    img_array = np.array(img_pil, dtype=np.float32) / 255.0
                                    timestep_bandes[band_name] = img_array
                                else:
                                    timestep_bandes[band_name] = np.zeros((224, 224), dtype=np.float32)
                            else:
                                timestep_bandes[band_name] = np.zeros((224, 224), dtype=np.float32)
                        except Exception as e:
                            print(f"⚠️ Erreur lors du découpage de la tuile complète {band_name}: {e}")
                            timestep_bandes[band_name] = np.zeros((224, 224), dtype=np.float32)
                    else:
                        # Bande découpée classique
                        band_path = band_info.get('path') if isinstance(band_info, dict) else band_info
                        if band_path and os.path.exists(band_path):
                            # Charger l'image et forcer la taille à 224x224 pour homogénéiser les tenseurs
                            img = Image.open(band_path).convert('L')  # Grayscale
                            if img.size != (224, 224):
                                img = img.resize((224, 224), Image.BILINEAR)
                            img_array = np.array(img, dtype=np.float32) / 255.0
                            timestep_bandes[band_name] = img_array
                        else:
                            # Remplir avec des zéros si la bande n'existe pas
                            timestep_bandes[band_name] = np.zeros((224, 224), dtype=np.float32)
                else:
                    # Remplir avec des zéros si la bande n'existe pas
                    timestep_bandes[band_name] = np.zeros((224, 224), dtype=np.float32)
            
            # Créer un array multi-bandes pour ce timestep
            bandes_array = np.stack([
                timestep_bandes.get('B02', np.zeros((224, 224))),
                timestep_bandes.get('B03', np.zeros((224, 224))),
                timestep_bandes.get('B04', np.zeros((224, 224))),
                timestep_bandes.get('B05', np.zeros((224, 224))),
                timestep_bandes.get('B06', np.zeros((224, 224))),
                timestep_bandes.get('B07', np.zeros((224, 224))),
                timestep_bandes.get('B08', np.zeros((224, 224))),
                timestep_bandes.get('B08A', np.zeros((224, 224))),
                timestep_bandes.get('B11', np.zeros((224, 224))),
                timestep_bandes.get('B12', np.zeros((224, 224))),
            ], axis=0)  # (10 bands, H, W)
            
            bandes_list.append(bandes_array)
        
        # Stacker tous les timesteps
        if not bandes_list:
            # Si aucune bande, créer un array vide
            temporal_bandes = np.zeros((1, 10, 224, 224), dtype=np.float32)
        else:
            temporal_bandes = np.stack(bandes_list, axis=0)  # (T, bands, H, W)
            # Padding si moins de timesteps que max_timesteps
            if self.max_timesteps and temporal_bandes.shape[0] < self.max_timesteps:
                pad_timesteps = self.max_timesteps - temporal_bandes.shape[0]
                pad = np.zeros((pad_timesteps, 10, 224, 224), dtype=np.float32)
                temporal_bandes = np.concatenate([temporal_bandes, pad], axis=0)
            # Si plus long, tronquer (déjà fait plus haut mais on sécurise)
            if self.max_timesteps and temporal_bandes.shape[0] > self.max_timesteps:
                temporal_bandes = temporal_bandes[:self.max_timesteps]
        
        # Convertir en tensor
        temporal_bandes = torch.from_numpy(temporal_bandes).float()
        
        # Appliquer les transformations si nécessaire
        if self.transform:
            temporal_bandes = self.transform(temporal_bandes)
        
        # Récupérer le label
        label = parcelle.get('label', 'UNKNOWN')
        label_idx = self.label_to_idx.get(label, 0)
        label_tensor = torch.tensor(label_idx, dtype=torch.long)
        
        return {
            'pixel_values': temporal_bandes,
            'labels': label_tensor,
            'parcelle_id': parcelle.get('parcelle_id', ''),
            'annee': parcelle.get('annee', None),
        }


class SentinelDatasetFromDB(Dataset):
    """
    Dataset qui charge directement depuis la base de données Django
    """
    
    def __init__(
        self,
        analyses: List,  # Liste d'AnalyseCulture
        num_classes: int,
        label_to_idx: Dict[str, int],
        transform: Optional[callable] = None,
        max_timesteps: Optional[int] = None,
    ):
        self.analyses = analyses
        self.num_classes = num_classes
        self.label_to_idx = label_to_idx
        self.transform = transform
        self.max_timesteps = max_timesteps
        
    def __len__(self):
        return len(self.analyses)
    
    def __getitem__(self, idx):
        analyse = self.analyses[idx]
        
        # IMPORTANT: Utiliser les données du RPG (TelepacParcelle) comme source de vérité
        # La culture est définie par la combinaison parcelle + année
        if analyse.parcelle:
            # Source de vérité: données du RPG
            label = analyse.parcelle.libelle_culture or analyse.parcelle.code_culture or 'UNKNOWN'
            parcelle_id = analyse.parcelle.code_parcelle
            annee = analyse.parcelle.annee
        else:
            # Fallback si pas de parcelle (ne devrait pas arriver en apprentissage)
            label = analyse.libelle_culture or analyse.code_culture or 'UNKNOWN'
            parcelle_id = ''
            annee = analyse.annee
        
        # Récupérer toutes les bandes pour cette analyse
        bandes = analyse.bandes.all().order_by('date_debut', 'nom_bande')
        
        # Grouper par date
        bandes_by_date = {}
        # OPTIMISATION: Si les bandes proviennent de tuiles complètes, utiliser directement les tuiles
        # Sinon, utiliser les bandes découpées existantes
        utiliser_tuiles_completes = False
        tuiles_zone = None
        
        # Vérifier si toutes les bandes proviennent de tuiles complètes
        bandes_avec_tuile = [b for b in bandes if b.tuile_zone]
        if bandes_avec_tuile:
            # Récupérer la zone et l'année depuis l'analyse
            zone = analyse.zone
            annee = analyse.annee
            
            if zone:
                # Importer ici pour éviter les imports circulaires
                from api.models import TuileZone
                tuiles_zone = TuileZone.objects.filter(
                    zone=zone,
                    annee=annee
                ).order_by('date_debut', 'nom_bande')
                
                if tuiles_zone.exists():
                    utiliser_tuiles_completes = True
                    print(f"📦 Utilisation des tuiles complètes pour l'analyse {analyse.id} (zone {zone.id})")
        
        if utiliser_tuiles_completes and tuiles_zone:
            # Grouper les tuiles par date
            for tuile in tuiles_zone:
                if not tuile.fichier:
                    continue
                date_key = str(tuile.date_debut)
                if date_key not in bandes_by_date:
                    bandes_by_date[date_key] = {}
                try:
                    file_path = tuile.fichier.path
                    if os.path.exists(file_path):
                        # Stocker le chemin de la tuile complète avec un marqueur spécial
                        # Le découpage sera fait à la volée dans __getitem__
                        bandes_by_date[date_key][tuile.nom_bande] = {
                            'type': 'tuile_complete',
                            'path': file_path,
                            'bbox': tuile.metadata.get('bbox'),
                            'parcelle_geometry': analyse.parcelle.geometry if analyse.parcelle else None
                        }
                except (ValueError, AttributeError):
                    pass
        else:
            # Mode classique: utiliser les bandes découpées existantes
            for bande in bandes:
                date_key = str(bande.date_debut)
                if date_key not in bandes_by_date:
                    bandes_by_date[date_key] = {}
                # Vérifier que le fichier existe
                if bande.fichier:
                    try:
                        file_path = bande.fichier.path
                        if os.path.exists(file_path):
                            bandes_by_date[date_key][bande.nom_bande] = {
                                'type': 'bande_decoupee',
                                'path': file_path
                            }
                    except (ValueError, AttributeError):
                        # Si le fichier n'existe pas ou n'est pas accessible, on l'ignore
                        pass
        
        # Créer la structure de données
        dates = sorted(bandes_by_date.keys())
        if self.max_timesteps:
            dates = dates[:self.max_timesteps]
        
        bandes_dict = {}
        for band_name in ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']:
            bandes_dict[band_name] = {}
            for i, date_key in enumerate(dates):
                band_info = bandes_by_date[date_key].get(band_name)
                if band_info:
                    bandes_dict[band_name][i] = band_info
        
        # Créer le dictionnaire de données
        parcelle_data = {
            'bandes': bandes_dict,
            'dates': dates,
            'label': label,  # Label du RPG (parcelle + année)
            'parcelle_id': parcelle_id,
            'annee': annee,  # Année de la parcelle RPG
        }
        
        # Utiliser SentinelDataset pour charger
        temp_dataset = SentinelDataset(
            [parcelle_data],
            self.num_classes,
            self.label_to_idx,
            self.transform,
            self.max_timesteps
        )
        
        return temp_dataset[0]

