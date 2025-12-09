#!/usr/bin/env python
"""
Script pour créer et uploader un dataset HuggingFace depuis les données Django
"""
import os
import sys
import django
from pathlib import Path

# Configuration Django
sys.path.append(str(Path(__file__).parent.parent.parent))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from datasets import Dataset, DatasetDict
from huggingface_hub import HfApi, login, create_repo
from api.models import AnalyseCulture, TelepacParcelle, BandeSentinel
from ml.utils.hf_config import HFConfig
import json
from typing import List, Dict
from tqdm import tqdm


def create_dataset_from_django(
    min_bandes_per_analyse=5,
    max_timesteps=20,
    test_size=0.2,
    val_size=0.1,
) -> DatasetDict:
    """
    Crée un dataset HuggingFace depuis les données Django
    
    Args:
        min_bandes_per_analyse: Nombre minimum de bandes par analyse
        max_timesteps: Nombre maximum de timesteps
        test_size: Proportion pour le test set
        val_size: Proportion pour le validation set
    
    Returns:
        DatasetDict avec 'train', 'validation', 'test'
    """
    from sklearn.model_selection import train_test_split
    
    print("📊 Création du dataset depuis Django...")
    
    # Récupérer les analyses avec parcelles RPG
    analyses = AnalyseCulture.objects.filter(
        parcelle__isnull=False,
        parcelle__libelle_culture__isnull=False,
        parcelle__libelle_culture__gt='',
    ).prefetch_related('bandes', 'parcelle').distinct()
    
    print(f"   Total analyses: {analyses.count()}")
    
    # Filtrer et préparer les données
    data = []
    for analyse in tqdm(analyses, desc="Préparation des données"):
        bandes_count = analyse.bandes.count()
        if bandes_count < min_bandes_per_analyse:
            continue
        
        if not analyse.parcelle or not analyse.parcelle.libelle_culture:
            continue
        
        # Récupérer les bandes
        bandes = analyse.bandes.all().order_by('date_debut', 'nom_bande')
        
        # Grouper par date
        bandes_by_date = {}
        for bande in bandes:
            date_key = str(bande.date_debut)
            if date_key not in bandes_by_date:
                bandes_by_date[date_key] = {}
            
            if bande.fichier:
                try:
                    file_path = bande.fichier.path
                    if os.path.exists(file_path):
                        bandes_by_date[date_key][bande.nom_bande] = file_path
                except:
                    pass
        
        dates = sorted(bandes_by_date.keys())[:max_timesteps]
        
        # Créer la structure de données
        bandes_data = {}
        for band_name in ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']:
            bandes_data[band_name] = {}
            for i, date_key in enumerate(dates):
                band_path = bandes_by_date[date_key].get(band_name)
                if band_path:
                    bandes_data[band_name][i] = band_path
        
        # Ajouter aux données
        data.append({
            'parcelle_id': analyse.parcelle.code_parcelle,
            'annee': analyse.parcelle.annee,
            'culture': analyse.parcelle.libelle_culture,
            'code_culture': analyse.parcelle.code_culture or '',
            'bandes': json.dumps(bandes_data),  # Sérialiser en JSON
            'dates': json.dumps(dates),
            'analyse_id': analyse.id,
        })
    
    print(f"   Données préparées: {len(data)} échantillons")
    
    if len(data) == 0:
        raise ValueError("Aucune donnée valide trouvée!")
    
    # Créer le mapping label->index
    labels = sorted(set(d['culture'] for d in data))
    label_to_idx = {label: idx for idx, label in enumerate(labels)}
    
    print(f"   Classes: {len(labels)}")
    
    # Créer le dataset
    dataset = Dataset.from_list(data)
    
    # Ajouter les features
    def add_label_idx(example):
        example['label'] = label_to_idx[example['culture']]
        return example
    
    dataset = dataset.map(add_label_idx)
    
    # Split train/test
    train_test = dataset.train_test_split(test_size=test_size, seed=42)
    
    # Split train/val
    train_val = train_test['train'].train_test_split(test_size=val_size, seed=42)
    
    # Créer le DatasetDict
    dataset_dict = DatasetDict({
        'train': train_val['train'],
        'validation': train_val['test'],
        'test': train_test['test'],
    })
    
    # Ajouter les métadonnées
    dataset_dict['train'] = dataset_dict['train'].add_column('label_to_idx', [label_to_idx] * len(dataset_dict['train']))
    
    print(f"\n   Split:")
    print(f"      Train: {len(dataset_dict['train'])}")
    print(f"      Validation: {len(dataset_dict['validation'])}")
    print(f"      Test: {len(dataset_dict['test'])}")
    
    return dataset_dict, label_to_idx


def upload_dataset_to_hub(
    dataset_dict: DatasetDict,
    repo_name: str,
    token: str = None,
    private: bool = False,
):
    """
    Upload un dataset vers le Hub HuggingFace
    
    Args:
        dataset_dict: DatasetDict à uploader
        repo_name: Nom du repo (ex: "username/idcultures-dataset")
        token: Token HuggingFace (optionnel)
        private: Si True, le repo sera privé
    """
    if token is None:
        token = HFConfig.get_token()
    
    if token:
        login(token=token)
    
    print(f"\n📤 Upload du dataset vers {repo_name}...")
    
    # Créer le repo s'il n'existe pas
    try:
        create_repo(repo_name, token=token, private=private, repo_type="dataset", exist_ok=True)
    except Exception as e:
        print(f"   Note: {e}")
    
    # Upload le dataset
    dataset_dict.push_to_hub(repo_name, token=token)
    
    print(f"✅ Dataset uploadé avec succès!")
    print(f"   URL: https://huggingface.co/datasets/{repo_name}")


def load_dataset_from_hub(repo_name: str, token: str = None):
    """
    Charge un dataset depuis le Hub HuggingFace
    
    Args:
        repo_name: Nom du repo (ex: "username/idcultures-dataset")
        token: Token HuggingFace (optionnel, nécessaire si privé)
    
    Returns:
        DatasetDict
    """
    from datasets import load_dataset
    
    print(f"📥 Chargement du dataset depuis {repo_name}...")
    
    if token is None:
        token = HFConfig.get_token()
    
    dataset_dict = load_dataset(repo_name, token=token)
    
    print(f"✅ Dataset chargé!")
    print(f"   Train: {len(dataset_dict['train'])}")
    print(f"   Validation: {len(dataset_dict['validation'])}")
    print(f"   Test: {len(dataset_dict['test'])}")
    
    return dataset_dict


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description='Créer et uploader un dataset HuggingFace')
    parser.add_argument('--create', action='store_true',
                       help='Créer le dataset depuis Django')
    parser.add_argument('--upload', action='store_true',
                       help='Uploader le dataset au Hub')
    parser.add_argument('--load', type=str, default=None,
                       help='Charger un dataset depuis le Hub (nom du repo)')
    parser.add_argument('--repo-name', type=str, default=None,
                       help='Nom du repo HuggingFace (ex: username/idcultures-dataset)')
    parser.add_argument('--private', action='store_true',
                       help='Créer un repo privé')
    parser.add_argument('--output-dir', type=str, default='./datasets',
                       help='Répertoire pour sauvegarder le dataset localement')
    
    args = parser.parse_args()
    
    if args.load:
        # Charger depuis le Hub
        dataset_dict = load_dataset_from_hub(args.load)
        print(f"\n✅ Dataset chargé depuis {args.load}")
        return
    
    if args.create:
        # Créer le dataset
        dataset_dict, label_to_idx = create_dataset_from_django()
        
        # Sauvegarder localement
        os.makedirs(args.output_dir, exist_ok=True)
        dataset_dict.save_to_disk(os.path.join(args.output_dir, "idcultures_dataset"))
        
        # Sauvegarder le mapping
        with open(os.path.join(args.output_dir, "label_to_idx.json"), 'w') as f:
            json.dump(label_to_idx, f, indent=2)
        
        print(f"\n✅ Dataset créé et sauvegardé dans {args.output_dir}")
        
        if args.upload and args.repo_name:
            # Uploader au Hub
            upload_dataset_to_hub(
                dataset_dict,
                args.repo_name,
                private=args.private
            )
    else:
        parser.print_help()


if __name__ == '__main__':
    main()

