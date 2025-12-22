#!/usr/bin/env python
"""
Script d'apprentissage principal pour IDCultures
Utilise HuggingFace pour entraîner un modèle de classification de cultures
basé sur l'évolution temporelle des bandes Sentinel-2
"""
import os
import sys
import django
import argparse
from pathlib import Path

# Configuration Django
sys.path.append(str(Path(__file__).parent.parent))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

import torch
import torch.nn as nn
from torch.utils.data import DataLoader
from sklearn.model_selection import train_test_split
from transformers import Trainer, TrainingArguments, EarlyStoppingCallback
from transformers.modeling_outputs import SequenceClassifierOutput

from api.models import AnalyseCulture, BandeSentinel, IndiceSentinel
from ml.data.dataset_hf import SentinelDatasetFromDB
from ml.models.huggingface.time_series_transformer import TimeSeriesTransformer
from ml.models.huggingface.vit_temporal import TemporalViT
from ml.utils.hf_config import HFConfig
from ml.utils.agronomic_indices import get_default_indices_list


class CultureClassificationModel(nn.Module):
    """
    Wrapper pour utiliser nos modèles avec HuggingFace Trainer
    """
    def __init__(self, model, num_classes):
        super().__init__()
        self.model = model
        self.num_classes = num_classes
        
    def forward(self, pixel_values=None, labels=None, **kwargs):
        # Le dataset retourne 'pixel_values' pour les données temporelles
        logits = self.model(pixel_values)
        
        loss = None
        if labels is not None:
            loss_fn = nn.CrossEntropyLoss()
            loss = loss_fn(logits, labels)
        
        return SequenceClassifierOutput(
            loss=loss,
            logits=logits,
        )


def compute_metrics(eval_pred):
    """Calcule les métriques d'évaluation"""
    import numpy as np
    from sklearn.metrics import accuracy_score, precision_recall_fscore_support, confusion_matrix
    
    predictions, labels = eval_pred
    predictions = np.argmax(predictions, axis=1)
    
    accuracy = accuracy_score(labels, predictions)
    precision, recall, f1, _ = precision_recall_fscore_support(
        labels, predictions, average='weighted', zero_division=0
    )
    
    return {
        'accuracy': accuracy,
        'precision': precision,
        'recall': recall,
        'f1': f1,
    }


def prepare_datasets(
    min_bandes_per_analyse=5,
    max_timesteps=20,
    test_size=0.2,
    val_size=0.1,
    min_samples_per_class=5,
    use_indices=True,
    indices_list=None,
):
    """
    Prépare les datasets d'entraînement, validation et test
    
    Args:
        min_bandes_per_analyse: Nombre minimum de bandes requises par analyse
        max_timesteps: Nombre maximum de timesteps à utiliser
        test_size: Proportion pour le test set
        val_size: Proportion pour le validation set (sur le train restant)
        min_samples_per_class: Nombre minimum d'échantillons par classe
        use_indices: Si True, utilise aussi les indices en plus des bandes brutes
        indices_list: Liste des indices à utiliser (None = détection automatique depuis les métadonnées)
    """
    print("📊 Préparation des datasets...")
    
    # IMPORTANT: Utiliser uniquement les analyses liées à une parcelle RPG (source de vérité)
    # La culture est définie par la combinaison parcelle + année dans TelepacParcelle
    analyses = AnalyseCulture.objects.filter(
        parcelle__isnull=False,  # Doit avoir une parcelle RPG
        parcelle__libelle_culture__isnull=False,  # La parcelle doit avoir un label
        parcelle__libelle_culture__gt='',  # Non vide
    ).prefetch_related('bandes', 'parcelle').distinct()
    
    print(f"   Total analyses avec parcelle RPG: {analyses.count()}")
    
    # Filtrer les analyses avec suffisamment de bandes
    valid_analyses = []
    for analyse in analyses:
        bandes = list(analyse.bandes.all())
        # Filtrer les bandes trop nuageuses si l'info est présente
        bandes_non_nuageuses = [
            b for b in bandes
            if not b.metadata or b.metadata.get('cloud_cover', 0) <= 20
        ]
        bandes_count = len(bandes_non_nuageuses)
        if bandes_count >= min_bandes_per_analyse:
            # Vérifier que la parcelle a bien un label
            if analyse.parcelle and analyse.parcelle.libelle_culture:
                valid_analyses.append(analyse)
    
    print(f"   Analyses avec >= {min_bandes_per_analyse} bandes: {len(valid_analyses)}")
    
    # Créer le mapping label -> index en utilisant les données du RPG
    labels = {}
    for analyse in valid_analyses:
        # Utiliser le label de la parcelle RPG (source de vérité)
        if analyse.parcelle:
            label = analyse.parcelle.libelle_culture
            if label:
                labels[label] = labels.get(label, 0) + 1
    
    # Filtrer les classes avec trop peu d'échantillons
    filtered_labels = {
        label: count for label, count in labels.items()
        if count >= min_samples_per_class
    }
    
    print(f"   Classes avec >= {min_samples_per_class} échantillons: {len(filtered_labels)}")
    
    # Filtrer les analyses pour ne garder que les classes valides
    # Utiliser le label de la parcelle RPG
    valid_analyses = [
        a for a in valid_analyses
        if a.parcelle and a.parcelle.libelle_culture in filtered_labels
    ]
    
    print(f"   Analyses finales: {len(valid_analyses)}")
    
    if len(valid_analyses) == 0:
        raise ValueError("Aucune analyse valide trouvée! Vérifiez vos données.")
    
    # Détecter les indices disponibles si use_indices est activé
    detected_indices_list = None
    if use_indices:
        if indices_list is None:
            # Détecter automatiquement depuis les métadonnées des IndiceSentinel
            all_indices = set()
            for analyse in valid_analyses:
                indices = analyse.indices.all()
                for indice in indices:
                    if indice.metadata and 'indices' in indice.metadata:
                        all_indices.update(indice.metadata['indices'])
            
            if all_indices:
                detected_indices_list = sorted(list(all_indices))
                print(f"\n   Indices détectés ({len(detected_indices_list)}): {', '.join(detected_indices_list[:10])}{'...' if len(detected_indices_list) > 10 else ''}")
            else:
                # Fallback vers la liste par défaut
                detected_indices_list = get_default_indices_list()
                print(f"\n   Aucun indice détecté dans les métadonnées, utilisation de la liste par défaut ({len(detected_indices_list)} indices)")
        else:
            detected_indices_list = indices_list
            print(f"\n   Utilisation de la liste d'indices fournie ({len(detected_indices_list)} indices)")
    else:
        print(f"\n   Indices désactivés, utilisation uniquement des bandes brutes")
    
    # Créer le mapping label -> index
    unique_labels = sorted(filtered_labels.keys())
    label_to_idx = {label: idx for idx, label in enumerate(unique_labels)}
    num_classes = len(unique_labels)
    
    print(f"\n   Classes de cultures ({num_classes}):")
    for label, idx in list(label_to_idx.items())[:10]:
        count = filtered_labels[label]
        print(f"      {idx}: {label} ({count} échantillons)")
    if len(unique_labels) > 10:
        print(f"      ... et {len(unique_labels) - 10} autres")
    
    # Split train/test en utilisant les labels du RPG
    train_analyses, test_analyses = train_test_split(
        valid_analyses,
        test_size=test_size,
        random_state=42,
        stratify=[a.parcelle.libelle_culture for a in valid_analyses if a.parcelle]
    )
    
    # Split train/val
    # Ajuster val_size pour garantir au moins 1 échantillon par classe dans le val set
    strat_labels_train = [a.parcelle.libelle_culture for a in train_analyses if a.parcelle]
    val_size_adj = val_size
    if len(train_analyses) * val_size_adj < num_classes:
        # Ex: si 6 classes et 36 samples, val_size doit être >= 6/36 = 0.166
        val_size_adj = min(0.5, max(val_size_adj, num_classes / max(1, len(train_analyses)) + 0.01))
    train_analyses, val_analyses = train_test_split(
        train_analyses,
        test_size=val_size_adj,
        random_state=42,
        stratify=strat_labels_train if len(strat_labels_train) == len(train_analyses) else None
    )
    
    print(f"\n   Split:")
    print(f"      Train: {len(train_analyses)}")
    print(f"      Val: {len(val_analyses)}")
    print(f"      Test: {len(test_analyses)}")
    
    # Créer les datasets
    train_dataset = SentinelDatasetFromDB(
        train_analyses,
        num_classes=num_classes,
        label_to_idx=label_to_idx,
        max_timesteps=max_timesteps,
        use_indices=use_indices,
        indices_list=detected_indices_list,
    )
    
    val_dataset = SentinelDatasetFromDB(
        val_analyses,
        num_classes=num_classes,
        label_to_idx=label_to_idx,
        max_timesteps=max_timesteps,
        use_indices=use_indices,
        indices_list=detected_indices_list,
    )
    
    test_dataset = SentinelDatasetFromDB(
        test_analyses,
        num_classes=num_classes,
        label_to_idx=label_to_idx,
        max_timesteps=max_timesteps,
        use_indices=use_indices,
        indices_list=detected_indices_list,
    )
    
    # Calculer le nombre total de canaux (bandes + indices)
    num_bands = 10  # B02, B03, B04, B05, B06, B07, B08, B08A, B11, B12
    num_indices = len(detected_indices_list) if use_indices and detected_indices_list else 0
    num_channels = num_bands + num_indices
    
    print(f"\n   Configuration des canaux:")
    print(f"      Bandes brutes: {num_bands}")
    print(f"      Indices: {num_indices}")
    print(f"      Total canaux: {num_channels}")
    
    return train_dataset, val_dataset, test_dataset, num_classes, label_to_idx, num_channels


def create_model(model_type, num_classes, num_channels=10, num_timesteps=20, **kwargs):
    """
    Crée un modèle selon le type spécifié
    
    Args:
        model_type: 'transformer' ou 'vit'
        num_classes: Nombre de classes
        num_channels: Nombre de canaux (bandes + indices)
        num_timesteps: Nombre de timesteps
    """
    if model_type == 'transformer':
        model = TimeSeriesTransformer(
            num_classes=num_classes,
            num_bands=num_channels,  # Le modèle utilise num_bands mais accepte maintenant bandes+indices
            num_timesteps=num_timesteps,
            **kwargs
        )
    elif model_type == 'vit':
        model = TemporalViT(
            num_classes=num_classes,
            num_bands=num_channels,  # Le modèle utilise num_bands mais accepte maintenant bandes+indices
            num_timesteps=num_timesteps,
            **kwargs
        )
    else:
        raise ValueError(f"Type de modèle inconnu: {model_type}. Utilisez 'transformer' ou 'vit'")
    
    return CultureClassificationModel(model, num_classes)


def train(
    model_type='transformer',
    output_dir='./models/checkpoints',
    num_epochs=10,
    batch_size=8,
    learning_rate=2e-5,
    max_timesteps=20,
    min_bandes_per_analyse=5,
    use_indices=True,
    indices_list=None,
    hub_repo=None,
    push_to_hub=False,
    **kwargs
):
    """
    Lance l'entraînement
    
    Args:
        model_type: Type de modèle ('transformer' ou 'vit')
        output_dir: Répertoire pour sauvegarder les checkpoints
        num_epochs: Nombre d'époques
        batch_size: Taille des batches
        learning_rate: Taux d'apprentissage
        max_timesteps: Nombre maximum de timesteps
        min_bandes_per_analyse: Nombre minimum de bandes par analyse
        use_indices: Si True, utilise aussi les indices en plus des bandes brutes
        indices_list: Liste des indices à utiliser (None = détection automatique)
        hub_repo: Nom du repo HuggingFace (optionnel)
        push_to_hub: Si True, upload le modèle au Hub après entraînement
    """
    print("🚀 Démarrage de l'entraînement IDCultures")
    print("=" * 60)
    
    # Préparer les datasets
    train_dataset, val_dataset, test_dataset, num_classes, label_to_idx, num_channels = prepare_datasets(
        min_bandes_per_analyse=min_bandes_per_analyse,
        max_timesteps=max_timesteps,
        use_indices=use_indices,
        indices_list=indices_list,
    )
    
    # Créer le modèle
    print(f"\n🏗️  Création du modèle ({model_type})...")
    model = create_model(
        model_type=model_type,
        num_classes=num_classes,
        num_channels=num_channels,  # Bandes + indices
        num_timesteps=max_timesteps,
        **kwargs
    )
    
    # Compter les paramètres
    total_params = sum(p.numel() for p in model.parameters())
    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    print(f"   Paramètres totaux: {total_params:,}")
    print(f"   Paramètres entraînables: {trainable_params:,}")
    
    # Arguments d'entraînement
    training_args = TrainingArguments(
        output_dir=output_dir,
        num_train_epochs=num_epochs,
        per_device_train_batch_size=batch_size,
        per_device_eval_batch_size=batch_size,
        learning_rate=learning_rate,
        weight_decay=0.01,
        warmup_steps=100,
        logging_dir=f"{output_dir}/logs",
        logging_steps=50,
        eval_strategy="steps",
        eval_steps=200,
        save_steps=200,
        save_total_limit=3,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        fp16=torch.cuda.is_available(),  # Utiliser fp16 si GPU disponible
        push_to_hub=push_to_hub and hub_repo is not None,
        hub_model_id=hub_repo if push_to_hub else None,
        report_to="none",
        dataloader_num_workers=4,
    )
    
    # Créer le trainer
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=train_dataset,
        eval_dataset=val_dataset,
        compute_metrics=compute_metrics,
        callbacks=[EarlyStoppingCallback(early_stopping_patience=3)],
    )
    
    # Lancer l'entraînement
    print(f"\n🎯 Paramètres d'entraînement:")
    print(f"   Epochs: {num_epochs}")
    print(f"   Batch size: {batch_size}")
    print(f"   Learning rate: {learning_rate}")
    print(f"   Max timesteps: {max_timesteps}")
    print(f"   Device: {'CUDA' if torch.cuda.is_available() else 'CPU'}")
    
    print(f"\n🏃 Démarrage de l'entraînement...")
    trainer.train()
    
    # Évaluer sur le test set
    print(f"\n📊 Évaluation sur le test set...")
    test_results = trainer.evaluate(test_dataset)
    print(f"   Test accuracy: {test_results.get('eval_accuracy', 0):.4f}")
    print(f"   Test F1: {test_results.get('eval_f1', 0):.4f}")
    
    # Sauvegarder le modèle final
    final_model_path = os.path.join(output_dir, "final_model")
    trainer.save_model(final_model_path)
    print(f"\n✅ Modèle sauvegardé dans {final_model_path}")
    
    # Sauvegarder le mapping label_to_idx et les métadonnées du modèle
    import json
    label_mapping_path = os.path.join(final_model_path, "label_to_idx.json")
    with open(label_mapping_path, 'w') as f:
        json.dump(label_to_idx, f, indent=2)
    print(f"✅ Mapping label->index sauvegardé dans {label_mapping_path}")
    
    # Récupérer la liste des indices depuis le dataset
    detected_indices_list = train_dataset.indices_list if hasattr(train_dataset, 'indices_list') else None
    
    # Sauvegarder les métadonnées du modèle (nombre de canaux, indices utilisés, etc.)
    model_metadata = {
        'num_channels': num_channels,
        'num_bands': 10,
        'num_indices': num_channels - 10 if use_indices else 0,
        'use_indices': use_indices,
        'indices_list': detected_indices_list if use_indices else None,
        'max_timesteps': max_timesteps,
        'model_type': model_type,
    }
    metadata_path = os.path.join(final_model_path, "model_metadata.json")
    with open(metadata_path, 'w') as f:
        json.dump(model_metadata, f, indent=2)
    print(f"✅ Métadonnées du modèle sauvegardées dans {metadata_path}")
    
    # Upload au Hub si demandé (ou si hub_repo est défini, upload automatique)
    if hub_repo:
        if push_to_hub:
            print(f"\n📤 Upload du modèle vers {hub_repo}...")
            trainer.push_to_hub()
            print(f"✅ Modèle uploadé avec succès!")
        else:
            print(f"\n💡 Modèle prêt pour upload. Utilisez --push-to-hub pour uploader vers {hub_repo}")
    
    return trainer, model, label_to_idx


def main():
    parser = argparse.ArgumentParser(description='Entraîner un modèle de classification de cultures')
    parser.add_argument('--model-type', type=str, default='transformer',
                       choices=['transformer', 'vit'],
                       help='Type de modèle à utiliser')
    parser.add_argument('--output-dir', type=str, default='./models/checkpoints',
                       help='Répertoire pour sauvegarder les checkpoints')
    parser.add_argument('--num-epochs', type=int, default=10,
                       help='Nombre d\'époques')
    parser.add_argument('--batch-size', type=int, default=8,
                       help='Taille des batches')
    parser.add_argument('--learning-rate', type=float, default=2e-5,
                       help='Taux d\'apprentissage')
    parser.add_argument('--max-timesteps', type=int, default=20,
                       help='Nombre maximum de timesteps')
    parser.add_argument('--min-bandes', type=int, default=5,
                       help='Nombre minimum de bandes par analyse')
    parser.add_argument('--use-indices', action='store_true', default=True,
                       help='Utiliser les indices en plus des bandes brutes')
    parser.add_argument('--no-indices', dest='use_indices', action='store_false',
                       help='Désactiver l\'utilisation des indices (utiliser uniquement les bandes brutes)')
    parser.add_argument('--indices-list', type=str, nargs='+', default=None,
                       help='Liste des indices à utiliser (par défaut: détection automatique)')
    parser.add_argument('--hub-repo', type=str, default=None,
                       help='Nom du repo HuggingFace (ex: username/idcultures-model)')
    parser.add_argument('--push-to-hub', action='store_true',
                       help='Upload le modèle au Hub après entraînement')
    
    args = parser.parse_args()
    
    # Configurer le token HuggingFace si nécessaire
    if args.push_to_hub or args.hub_repo:
        token = HFConfig.get_token()
        if not token:
            print("⚠️  Token HuggingFace non trouvé. Utilisez HUGGINGFACE_TOKEN ou --hub-repo")
            if args.push_to_hub:
                print("   Upload au Hub désactivé.")
                args.push_to_hub = False
    
    train(
        model_type=args.model_type,
        output_dir=args.output_dir,
        num_epochs=args.num_epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        max_timesteps=args.max_timesteps,
        min_bandes_per_analyse=args.min_bandes,
        use_indices=args.use_indices,
        indices_list=args.indices_list,
        hub_repo=args.hub_repo,
        push_to_hub=args.push_to_hub,
    )


if __name__ == '__main__':
    main()

