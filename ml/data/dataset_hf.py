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
        
        # Charger les bandes et indices pour tous les timesteps
        timesteps_list = []
        dates_list = parcelle.get('dates', [])
        
        # Trier par date
        if dates_list:
            sorted_indices = sorted(range(len(dates_list)), key=lambda i: dates_list[i])
        else:
            sorted_indices = list(range(len(parcelle.get('bandes', {}))))
        
        # Limiter le nombre de timesteps si nécessaire
        if self.max_timesteps:
            sorted_indices = sorted_indices[:self.max_timesteps]
        
        for i in sorted_indices:
            # Charger les bandes brutes
            timestep_bandes = {}
            for band_name in self.band_names:
                band_path = parcelle.get('bandes', {}).get(band_name, {}).get(i)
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
            
            # Charger les indices si activé
            timestep_indices = {}
            if self.use_indices:
                date_key = dates_list[i] if dates_list else str(i)
                indices_path = parcelle.get('indices', {}).get(date_key)
                
                if indices_path and os.path.exists(indices_path):
                    # Charger le fichier TIFF multi-bandes
                    indices_dict = load_tiff_multiband(indices_path, target_size=(224, 224))
                    if indices_dict:
                        # Filtrer selon indices_list si spécifié
                        if self.indices_list:
                            for idx_name in self.indices_list:
                                if idx_name in indices_dict:
                                    timestep_indices[idx_name] = indices_dict[idx_name]
                                else:
                                    # Remplir avec des zéros si l'indice n'existe pas
                                    timestep_indices[idx_name] = np.zeros((224, 224), dtype=np.float32)
                        else:
                            # Utiliser tous les indices disponibles
                            timestep_indices = indices_dict
                
                # Si pas d'indices disponibles, remplir avec des zéros
                if not timestep_indices and self.indices_list:
                    for idx_name in self.indices_list:
                        timestep_indices[idx_name] = np.zeros((224, 224), dtype=np.float32)
            
            # Créer un array multi-bandes pour ce timestep (bandes + indices)
            channels_list = []
            
            # Ajouter les bandes brutes dans l'ordre
            for band_name in self.band_names:
                channels_list.append(timestep_bandes.get(band_name, np.zeros((224, 224), dtype=np.float32)))
            
            # Ajouter les indices dans l'ordre spécifié (ou ordre alphabétique)
            if self.use_indices and timestep_indices:
                if self.indices_list:
                    # Utiliser l'ordre spécifié
                    for idx_name in self.indices_list:
                        if idx_name in timestep_indices:
                            channels_list.append(timestep_indices[idx_name])
                        else:
                            channels_list.append(np.zeros((224, 224), dtype=np.float32))
                else:
                    # Ordre alphabétique
                    sorted_indices_names = sorted(timestep_indices.keys())
                    for idx_name in sorted_indices_names:
                        channels_list.append(timestep_indices[idx_name])
            
            # Stacker tous les canaux: (num_channels, H, W)
            timestep_array = np.stack(channels_list, axis=0)
            timesteps_list.append(timestep_array)
        
        # Stacker tous les timesteps
        if not timesteps_list:
            # Si aucun timestep, créer un array vide
            num_channels = self.num_bands + (len(self.indices_list) if self.use_indices and self.indices_list else 0)
            temporal_data = np.zeros((1, num_channels, 224, 224), dtype=np.float32)
        else:
            temporal_data = np.stack(timesteps_list, axis=0)  # (T, channels, H, W)
            # Padding si moins de timesteps que max_timesteps
            if self.max_timesteps and temporal_data.shape[0] < self.max_timesteps:
                pad_timesteps = self.max_timesteps - temporal_data.shape[0]
                num_channels = temporal_data.shape[1]
                pad = np.zeros((pad_timesteps, num_channels, 224, 224), dtype=np.float32)
                temporal_data = np.concatenate([temporal_data, pad], axis=0)
            # Si plus long, tronquer (déjà fait plus haut mais on sécurise)
            if self.max_timesteps and temporal_data.shape[0] > self.max_timesteps:
                temporal_data = temporal_data[:self.max_timesteps]
        
        # Convertir en tensor
        temporal_data = torch.from_numpy(temporal_data).float()
        
        # Appliquer les transformations si nécessaire
        if self.transform:
            temporal_data = self.transform(temporal_data)
        
        # Récupérer le label
        label = parcelle.get('label', 'UNKNOWN')
        label_idx = self.label_to_idx.get(label, 0)
        label_tensor = torch.tensor(label_idx, dtype=torch.long)
        
        return {
            'pixel_values': temporal_data,
            'labels': label_tensor,
            'parcelle_id': parcelle.get('parcelle_id', ''),
            'annee': parcelle.get('annee', None),
        }


class SentinelDatasetFromDB(Dataset):
    """
    Dataset qui charge directement depuis la base de données Django
    Supporte les bandes brutes ET les indices
    """
    
    def __init__(
        self,
        analyses: List,  # Liste d'AnalyseCulture
        num_classes: int,
        label_to_idx: Dict[str, int],
        transform: Optional[callable] = None,
        max_timesteps: Optional[int] = None,
        use_indices: bool = True,
        indices_list: Optional[List[str]] = None,
    ):
        self.analyses = analyses
        self.num_classes = num_classes
        self.label_to_idx = label_to_idx
        self.transform = transform
        self.max_timesteps = max_timesteps
        self.use_indices = use_indices
        self.indices_list = indices_list
        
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
        
        # Récupérer les indices si activé
        indices_by_date = {}
        if self.use_indices:
            from api.models import IndiceSentinel
            indices = analyse.indices.all().order_by('date_debut')
            for indice in indices:
                date_key = str(indice.date_debut)
                if indice.fichier:
                    try:
                        file_path = indice.fichier.path
                        if os.path.exists(file_path):
                            indices_by_date[date_key] = file_path
                    except (ValueError, AttributeError):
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
            'indices': indices_by_date,  # Ajouter les indices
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
            self.max_timesteps,
            use_indices=self.use_indices,
            indices_list=self.indices_list,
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

