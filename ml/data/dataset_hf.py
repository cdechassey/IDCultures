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
from datetime import datetime, date
from ml.utils.agronomic_indices import (
    calculate_all_indices, 
    normalize_indices_for_model,
    get_num_indices_channels,
    get_default_indices_list,
)
from ml.utils.scl_cloud_mask import (
    load_scl_band,
    create_cloud_mask,
    apply_cloud_mask,
    get_cloud_coverage,
)
from ml.models.huggingface.phenological_features import (
    calculate_phenological_features,
    create_phenological_encoding,
    get_crop_dates,
)
from datetime import timedelta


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
        use_agronomic_indices: bool = True,
        use_phenological_features: bool = True,
        dates_json_path: Optional[str] = None,
        indices_list: Optional[List[str]] = None,
        use_scl_mask: bool = True,
        strict_cloud_mask: bool = True,
    ):
        """
        Args:
            parcelles_data: Liste de dictionnaires avec:
                - 'bandes': dict avec clés 'B02', 'B03', etc. et valeurs = chemins fichiers
                - 'dates': liste de dates correspondantes (strings ou dates)
                - 'label': code_culture ou libelle_culture
                - 'parcelle_id': identifiant de la parcelle
                - 'code_culture': code de la culture (optionnel, pour features phénologiques)
                - 'annee': année de la campagne (optionnel)
            num_classes: Nombre de classes de cultures
            label_to_idx: Mapping label -> index
            transform: Transformations à appliquer (augmentation)
            max_timesteps: Nombre maximum de timesteps à utiliser (None = tous)
            use_agronomic_indices: Si True, calcule les indices agronomiques (NDVI, EVI, etc.)
            use_phenological_features: Si True, calcule les features phénologiques
            dates_json_path: Chemin vers le fichier JSON des dates de semis/récolte
            indices_list: Liste des indices à calculer (None = tous les indices disponibles)
        """
        self.parcelles_data = parcelles_data
        self.num_classes = num_classes
        self.label_to_idx = label_to_idx
        self.transform = transform
        self.max_timesteps = max_timesteps
        self.use_agronomic_indices = use_agronomic_indices
        self.use_phenological_features = use_phenological_features
        self.dates_json_path = dates_json_path
        self.filter_by_crop_period = True  # Pour l'apprentissage, filtrer selon période semis-récolte
        self.indices_list = indices_list  # Liste des indices à calculer
        self.use_scl_mask = use_scl_mask  # Utiliser le masque SCL pour masquer les nuages
        self.strict_cloud_mask = strict_cloud_mask  # Mode strict pour le masque (apprentissage)
        # Calculer le nombre de channels dynamiquement
        self.num_base_bands = 10  # B02, B03, B04, B05, B06, B07, B08, B08A, B11, B12
        if self.use_agronomic_indices:
            if self.indices_list is None:
                self.indices_list = get_default_indices_list()
            self.num_indices = len(self.indices_list)
            self.num_channels = self.num_base_bands + self.num_indices
        else:
            self.num_indices = 0
            self.num_channels = self.num_base_bands
        
    def __len__(self):
        return len(self.parcelles_data)
    
    def __getitem__(self, idx):
        parcelle = self.parcelles_data[idx]
        
        # Charger les bandes pour tous les timesteps
        bandes_list = []
        indices_list = []  # Pour stocker les indices agronomiques
        dates_list = parcelle.get('dates', [])
        
        # Convertir les dates en objets date si nécessaire
        parsed_dates = []
        for d in dates_list:
            if isinstance(d, str):
                try:
                    parsed_dates.append(datetime.strptime(d, '%Y-%m-%d').date())
                except:
                    try:
                        parsed_dates.append(datetime.fromisoformat(d).date())
                    except:
                        parsed_dates.append(None)
            elif isinstance(d, date):
                parsed_dates.append(d)
            else:
                parsed_dates.append(None)
        
        # Filtrer les dates selon la période semis-récolte si en mode apprentissage
        if self.filter_by_crop_period:
            code_culture = parcelle.get('code_culture')
            annee = parcelle.get('annee')
            crop_dates = None
            if code_culture and annee:
                crop_dates = get_crop_dates(code_culture, annee, self.dates_json_path)
            
            if crop_dates:
                # Étendre la période de ±1 mois
                semis_debut = crop_dates['semis_debut'] - timedelta(days=30)
                recolte_fin = crop_dates['recolte_fin'] + timedelta(days=30)
                
                # Filtrer les dates dans cette période
                filtered_date_tuples = [
                    (i, d) for i, d in enumerate(parsed_dates)
                    if d is not None and semis_debut <= d <= recolte_fin
                ]
            else:
                # Si pas de dates de culture, garder toutes les dates
                filtered_date_tuples = [(i, d) for i, d in enumerate(parsed_dates) if d is not None]
        else:
            # Mode prédiction : garder toutes les dates disponibles
            filtered_date_tuples = [(i, d) for i, d in enumerate(parsed_dates) if d is not None]
        
        # Trier par date
        if filtered_date_tuples:
            filtered_date_tuples.sort(key=lambda x: x[1])
            sorted_indices = [i for i, _ in filtered_date_tuples]
            sorted_dates = [d for _, d in filtered_date_tuples]
        else:
            sorted_indices = list(range(len(parcelle.get('bandes', {}))))
            sorted_dates = [None] * len(sorted_indices)
        
        # Répartir uniformément les timesteps sur la période si nécessaire
        if self.max_timesteps and len(sorted_dates) > 0:
            if len(sorted_dates) < self.max_timesteps:
                # Si on a moins de timesteps que max_timesteps, répartir uniformément
                # sur la période semis-récolte (ou période disponible)
                if self.filter_by_crop_period and code_culture and annee and crop_dates:
                    # Utiliser la période semis-récolte ±1 mois
                    period_start = crop_dates['semis_debut'] - timedelta(days=30)
                    period_end = crop_dates['recolte_fin'] + timedelta(days=30)
                else:
                    # Utiliser la période des dates disponibles
                    period_start = sorted_dates[0]
                    period_end = sorted_dates[-1]
                
                # Calculer les dates cibles uniformément espacées sur la période
                total_days = (period_end - period_start).days
                if total_days > 0:
                    # Répartir max_timesteps dates uniformément sur la période
                    target_dates = [
                        period_start + timedelta(days=int(total_days * i / (self.max_timesteps - 1)))
                        for i in range(self.max_timesteps)
                    ]
                else:
                    # Si période nulle, utiliser toutes les dates disponibles (pas de répétition)
                    target_dates = sorted_dates
                
                # Pour chaque date cible, trouver le timestep le plus proche dans les données disponibles
                new_sorted_indices = []
                new_sorted_dates = []
                for target_date in target_dates:
                    # Trouver la date disponible la plus proche
                    closest_idx = min(
                        range(len(sorted_dates)),
                        key=lambda i: abs((sorted_dates[i] - target_date).days) if sorted_dates[i] else float('inf')
                    )
                    new_sorted_indices.append(sorted_indices[closest_idx])
                    new_sorted_dates.append(sorted_dates[closest_idx])
                
                sorted_indices = new_sorted_indices
                sorted_dates = new_sorted_dates
            elif len(sorted_dates) > self.max_timesteps:
                # Si plus de timesteps que max_timesteps, sélectionner uniformément
                # Répartir max_timesteps indices uniformément parmi les timesteps disponibles
                step = len(sorted_dates) / self.max_timesteps
                selected_indices = [int(i * step) for i in range(self.max_timesteps)]
                sorted_indices = [sorted_indices[i] for i in selected_indices]
                sorted_dates = [sorted_dates[i] for i in selected_indices]
        
        for i, date_obj in zip(sorted_indices, sorted_dates):
            timestep_bandes = {}
            
            # Charger la bande SCL pour le masque de nuages
            scl_path = parcelle['bandes'].get('SCL', {}).get(i)
            cloud_mask = None
            if self.use_scl_mask and scl_path and os.path.exists(scl_path):
                scl_array = load_scl_band(scl_path, target_size=(224, 224))
                if scl_array is not None:
                    cloud_mask = create_cloud_mask(scl_array, strict=self.strict_cloud_mask)
            
            # Charger les bandes spectrales
            for band_name in ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']:
                band_path = parcelle['bandes'].get(band_name, {}).get(i)
                if band_path and os.path.exists(band_path):
                    # Charger l'image et forcer la taille à 224x224 pour homogénéiser les tenseurs
                    img = Image.open(band_path).convert('L')  # Grayscale
                    if img.size != (224, 224):
                        img = img.resize((224, 224), Image.BILINEAR)
                    img_array = np.array(img, dtype=np.float32) / 255.0
                    
                    # Appliquer le masque de nuages si disponible
                    if cloud_mask is not None:
                        img_array = apply_cloud_mask(img_array, cloud_mask, fill_value=0.0)
                    
                    timestep_bandes[band_name] = img_array
                else:
                    # Remplir avec des zéros si la bande n'existe pas
                    timestep_bandes[band_name] = np.zeros((224, 224), dtype=np.float32)
            
            # Calculer les indices agronomiques si demandé
            timestep_indices = {}
            if self.use_agronomic_indices:
                indices = calculate_all_indices(timestep_bandes, self.indices_list)
                normalized_indices = normalize_indices_for_model(indices)
                timestep_indices = normalized_indices
            
            # Créer un array multi-bandes pour ce timestep
            # Ordre standard des bandes Sentinel-2
            band_names = ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']
            bandes_array = np.stack([
                timestep_bandes.get(band_name, np.zeros((224, 224), dtype=np.float32))
                for band_name in band_names
            ], axis=0)  # (num_bands, H, W)
            
            # Ajouter les indices comme channels additionnels de manière dynamique
            if timestep_indices:
                # Trier les indices par ordre alphabétique pour garantir la cohérence
                sorted_indices = sorted(timestep_indices.keys())
                indices_array = np.stack([
                    timestep_indices[idx_name]
                    for idx_name in sorted_indices
                ], axis=0)  # (num_indices, H, W)
                bandes_array = np.concatenate([bandes_array, indices_array], axis=0)  # (num_bands + num_indices, H, W)
            
            bandes_list.append(bandes_array)
            indices_list.append(timestep_indices)
        
        # Stacker tous les timesteps
        if not bandes_list:
            # Si aucune bande, créer un array vide avec le bon nombre de channels
            temporal_bandes = np.zeros((1, self.num_channels, 224, 224), dtype=np.float32)
            sorted_dates = [None]
        else:
            temporal_bandes = np.stack(bandes_list, axis=0)  # (T, channels, H, W)
            # Pas de padding : on utilise exactement le nombre de timesteps disponibles
            # (déjà répartis uniformément si nécessaire dans la section précédente)
        
        # Convertir en tensor
        temporal_bandes = torch.from_numpy(temporal_bandes).float()
        
        # Appliquer les transformations si nécessaire
        if self.transform:
            temporal_bandes = self.transform(temporal_bandes)
        
        # Calculer les features phénologiques si demandé
        phenological_features = None
        phenological_encoding = None
        if self.use_phenological_features and any(d is not None for d in sorted_dates):
            # Extraire la série NDVI pour calculer les features
            valid_dates = [d for d in sorted_dates if d is not None]
            if valid_dates and indices_list:
                # Calculer NDVI moyen par timestep (moyenne spatiale)
                ndvi_series = []
                valid_indices = []
                for i, (d, idx_dict) in enumerate(zip(sorted_dates, indices_list)):
                    if d is not None and idx_dict and 'NDVI' in idx_dict:
                        ndvi_mean = float(np.mean(idx_dict['NDVI']))
                        ndvi_series.append(ndvi_mean)
                        valid_indices.append(i)
                
                if ndvi_series:
                    code_culture = parcelle.get('code_culture')
                    annee = parcelle.get('annee')
                    phenological_features = calculate_phenological_features(
                        np.array(ndvi_series),
                        [valid_dates[i] for i in valid_indices],
                        code_culture,
                        annee,
                        self.dates_json_path,
                    )
                    
                    # Créer l'encoding phénologique
                    phenological_encoding = create_phenological_encoding(
                        valid_dates,
                        code_culture,
                        annee,
                        self.dates_json_path,
                    )
                    # Padding pour correspondre au nombre de timesteps
                # Ajuster la taille de l'encoding pour correspondre au nombre de timesteps
                # (pas de padding, on tronque ou on répète si nécessaire)
                if phenological_encoding.shape[0] < temporal_bandes.shape[0]:
                    # Répéter le dernier encoding si nécessaire
                    last_encoding = phenological_encoding[-1:]
                    repeat_count = temporal_bandes.shape[0] - phenological_encoding.shape[0]
                    repeated = np.repeat(last_encoding, repeat_count, axis=0)
                    phenological_encoding = np.concatenate([phenological_encoding, repeated], axis=0)
                elif phenological_encoding.shape[0] > temporal_bandes.shape[0]:
                    # Tronquer si trop long
                    phenological_encoding = phenological_encoding[:temporal_bandes.shape[0]]
        
        # Récupérer le label
        label = parcelle.get('label', 'UNKNOWN')
        label_idx = self.label_to_idx.get(label, 0)
        label_tensor = torch.tensor(label_idx, dtype=torch.long)
        
        result = {
            'pixel_values': temporal_bandes,
            'labels': label_tensor,
            'parcelle_id': parcelle.get('parcelle_id', ''),
            'annee': parcelle.get('annee', None),
        }
        
        # Ajouter les features phénologiques si disponibles
        if phenological_features is not None:
            result['phenological_features'] = torch.tensor(
                list(phenological_features.values()), dtype=torch.float32
            )
        
        if phenological_encoding is not None:
            result['phenological_encoding'] = torch.from_numpy(phenological_encoding).float()
        
        return result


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
        use_agronomic_indices: bool = True,
        use_phenological_features: bool = True,
        dates_json_path: Optional[str] = None,
        filter_by_crop_period: bool = True,  # Pour l'apprentissage
        indices_list: Optional[List[str]] = None,
        use_scl_mask: bool = True,
        strict_cloud_mask: bool = True,
    ):
        self.analyses = analyses
        self.num_classes = num_classes
        self.label_to_idx = label_to_idx
        self.transform = transform
        self.max_timesteps = max_timesteps
        self.use_agronomic_indices = use_agronomic_indices
        self.use_phenological_features = use_phenological_features
        self.dates_json_path = dates_json_path
        self.filter_by_crop_period = filter_by_crop_period
        self.indices_list = indices_list
        self.use_scl_mask = use_scl_mask
        self.strict_cloud_mask = strict_cloud_mask
        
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
        # Inclure aussi SCL dans les bandes disponibles
        for band_name in ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12', 'SCL']:
            bandes_dict[band_name] = {}
            for i, date_key in enumerate(dates):
                band_path = bandes_by_date[date_key].get(band_name)
                if band_path:
                    bandes_dict[band_name][i] = band_path
        
        # Récupérer le code_culture pour les features phénologiques
        code_culture = None
        if analyse.parcelle:
            code_culture = analyse.parcelle.code_culture
        elif analyse.code_culture:
            code_culture = analyse.code_culture
        
        # Convertir les dates en objets date
        parsed_dates = []
        for date_str in dates:
            try:
                parsed_dates.append(datetime.strptime(date_str, '%Y-%m-%d').date())
            except:
                try:
                    parsed_dates.append(datetime.fromisoformat(date_str).date())
                except:
                    parsed_dates.append(None)
        
        # Créer le dictionnaire de données
        parcelle_data = {
            'bandes': bandes_dict,
            'dates': parsed_dates,  # Utiliser les dates parsées
            'label': label,  # Label du RPG (parcelle + année)
            'parcelle_id': parcelle_id,
            'annee': annee,  # Année de la parcelle RPG
            'code_culture': code_culture,  # Code culture pour features phénologiques
        }
        
        # Utiliser SentinelDataset pour charger
        temp_dataset = SentinelDataset(
            [parcelle_data],
            self.num_classes,
            self.label_to_idx,
            self.transform,
            self.max_timesteps,
            self.use_agronomic_indices,
            self.use_phenological_features,
            self.dates_json_path,
            self.indices_list,
            self.use_scl_mask,
            self.strict_cloud_mask,
        )
        # Définir le mode de filtrage
        temp_dataset.filter_by_crop_period = self.filter_by_crop_period
        
        return temp_dataset[0]

