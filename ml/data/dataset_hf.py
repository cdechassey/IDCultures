"""
Dataset PyTorch compatible avec Hugging Face pour les données Sentinel-2
"""
import torch
from torch.utils.data import Dataset
import numpy as np
from typing import Dict, List, Optional
from transformers import AutoImageProcessor
from PIL import Image
import os
import rasterio


class SentinelDataset(Dataset):
    """
    Dataset PyTorch pour les données Sentinel-2 multi-temporelles
    Compatible avec les trainers Hugging Face
    Supporte les bandes brutes ET les indices
    """
    
    def __init__(
        self,
        parcelles_data: List[Dict],
        num_classes: int,
        label_to_idx: Dict[str, int],
        transform: Optional[callable] = None,
        max_timesteps: Optional[int] = None,
        use_indices: bool = True,
        indices_list: Optional[List[str]] = None,
    ):
        """
        Args:
            parcelles_data: Liste de dictionnaires avec:
                - 'bandes': dict avec clés 'B02', 'B03', etc. et valeurs = chemins fichiers
                - 'indices': dict avec clés = dates et valeurs = chemins fichiers TIFF indices
                - 'dates': liste de dates correspondantes
                - 'label': code_culture ou libelle_culture
                - 'parcelle_id': identifiant de la parcelle
            num_classes: Nombre de classes de cultures
            label_to_idx: Mapping label -> index
            transform: Transformations à appliquer (augmentation)
            max_timesteps: Nombre maximum de timesteps à utiliser (None = tous)
            use_indices: Si True, charge aussi les indices en plus des bandes
            indices_list: Liste des noms d'indices à utiliser (None = tous ceux disponibles)
        """
        self.parcelles_data = parcelles_data
        self.num_classes = num_classes
        self.label_to_idx = label_to_idx
        self.transform = transform
        self.max_timesteps = max_timesteps
        self.use_indices = use_indices
        self.indices_list = indices_list
        # Ordre des bandes brutes (10 bandes)
        self.band_names = ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']
        self.num_bands = len(self.band_names)
        
    def __len__(self):
        return len(self.parcelles_data)
    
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
                band_path = parcelle['bandes'].get(band_name, {}).get(i)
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
        for bande in bandes:
            date_key = str(bande.date_debut)
            if date_key not in bandes_by_date:
                bandes_by_date[date_key] = {}
            # Vérifier que le fichier existe
            if bande.fichier:
                try:
                    file_path = bande.fichier.path
                    if os.path.exists(file_path):
                        bandes_by_date[date_key][bande.nom_bande] = file_path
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
                band_path = bandes_by_date[date_key].get(band_name)
                if band_path:
                    bandes_dict[band_name][i] = band_path
        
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


def load_tiff_multiband(file_path: str, target_size: Optional[tuple] = None) -> Optional[Dict[str, np.ndarray]]:
    """
    Charge un fichier TIFF multi-bandes et retourne un dictionnaire avec les bandes
    
    Args:
        file_path: Chemin vers le fichier TIFF
        target_size: Taille cible (height, width) pour redimensionner les bandes. Si None, garde la taille originale.
    
    Returns:
        Dictionnaire avec les noms des bandes comme clés et les arrays numpy comme valeurs
    """
    if not os.path.exists(file_path):
        print(f"⚠️ Fichier TIFF non trouvé: {file_path}")
        return None
    
    try:
        with rasterio.open(file_path) as src:
            bands_dict = {}
            
            for idx in range(1, src.count + 1):
                # Lire la bande
                band_data = src.read(idx)
                
                # Si c'est une image multi-bandes, prendre la première dimension
                if len(band_data.shape) == 3:
                    band_data = band_data[0]
                
                # Récupérer le nom de la bande depuis la description
                band_name = src.descriptions[idx - 1] if src.descriptions else f"band_{idx}"
                
                # Si pas de description, essayer de deviner depuis le nom du fichier ou utiliser un nom par défaut
                if not band_name or band_name == '':
                    band_name = f"band_{idx}"
                
                # Redimensionner si nécessaire
                if target_size:
                    from PIL import Image
                    height, width = target_size
                    if band_data.shape != (height, width):
                        # Convertir en PIL Image pour le redimensionnement
                        # Normaliser d'abord entre 0-255 si nécessaire
                        if band_data.max() <= 1.0:
                            band_data_uint8 = (band_data * 255).astype(np.uint8)
                        else:
                            band_data_uint8 = np.clip(band_data, 0, 255).astype(np.uint8)
                        
                        img = Image.fromarray(band_data_uint8, mode='L')
                        img = img.resize((width, height), Image.BILINEAR)
                        band_data = np.array(img, dtype=np.float32) / 255.0
                
                bands_dict[band_name] = band_data.astype(np.float32)
            
            return bands_dict
            
    except Exception as e:
        print(f"⚠️ Erreur lors du chargement du TIFF {file_path}: {e}")
        import traceback
        traceback.print_exc()
        return None

