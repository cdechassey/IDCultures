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
from transformers import Trainer, TrainingArguments, EarlyStoppingCallback, TrainerCallback
from transformers.modeling_outputs import SequenceClassifierOutput

from api.models import AnalyseCulture, BandeSentinel
from ml.data.dataset_hf import SentinelDatasetFromDB
from ml.models.huggingface.time_series_transformer import TimeSeriesTransformer
from ml.models.huggingface.vit_temporal import TemporalViT
from ml.utils.hf_config import HFConfig


class SaveLabelMappingCallback(TrainerCallback):
    """Callback pour sauvegarder label_to_idx dans chaque checkpoint"""
    def __init__(self, label_to_idx):
        self.label_to_idx = label_to_idx
    
    def on_save(self, args, state, control, model=None, **kwargs):
        """Sauvegarde label_to_idx lors de chaque sauvegarde de checkpoint"""
        import json
        checkpoint_dir = state.output_dir if hasattr(state, 'output_dir') else args.output_dir
        if state.global_step > 0:  # Ne pas sauvegarder au step 0
            checkpoint_path = os.path.join(checkpoint_dir, f"checkpoint-{state.global_step}")
            label_mapping_path = os.path.join(checkpoint_path, "label_to_idx.json")
            os.makedirs(checkpoint_path, exist_ok=True)
            with open(label_mapping_path, 'w') as f:
                json.dump(self.label_to_idx, f, indent=2)
        return control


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
    max_timesteps=50,  # Augmenté de 20 à 50 pour plus de dates
    test_size=0.2,
    val_size=0.1,
    min_samples_per_class=5,
    use_agronomic_indices=True,
    use_phenological_features=True,
    dates_json_path=None,
    use_scl_mask=True,
    strict_cloud_mask=True,
    annee=None,  # Filtrer par année spécifique (None = toutes les années)
):
    """
    Prépare les datasets d'entraînement, validation et test
    
    Args:
        min_bandes_per_analyse: Nombre minimum de bandes requises par analyse
        max_timesteps: Nombre maximum de timesteps à utiliser
        test_size: Proportion pour le test set
        val_size: Proportion pour le validation set (sur le train restant)
        min_samples_per_class: Nombre minimum d'échantillons par classe
    """
    print("📊 Préparation des datasets...")
    
    # IMPORTANT: Utiliser uniquement les analyses liées à une parcelle RPG (source de vérité)
    # La culture est définie par la combinaison parcelle + année dans TelepacParcelle
    analyses = AnalyseCulture.objects.filter(
        parcelle__isnull=False,  # Doit avoir une parcelle RPG
        parcelle__libelle_culture__isnull=False,  # La parcelle doit avoir un label
        parcelle__libelle_culture__gt='',  # Non vide
    )
    
    # Filtrer par année si spécifiée
    if annee is not None:
        analyses = analyses.filter(annee=annee)
        print(f"   Filtrage par année: {annee}")
    
    analyses = analyses.prefetch_related('bandes', 'parcelle').distinct()
    
    print(f"   Total analyses avec parcelle RPG: {analyses.count()}")
    
    # Filtrer les analyses avec suffisamment de bandes
    # Si on utilise SCL, on peut aussi filtrer par couverture nuageuse
    from ml.utils.scl_cloud_mask import get_cloud_coverage, load_scl_band
    
    valid_analyses = []
    for analyse in analyses:
        bandes = list(analyse.bandes.all())
        
        # Si on utilise SCL, vérifier la couverture nuageuse
        if use_scl_mask:
            # Chercher une bande SCL pour cette analyse
            scl_bandes = [b for b in bandes if b.nom_bande == 'SCL']
            if scl_bandes:
                # Utiliser la première bande SCL pour vérifier la couverture
                scl_bande = scl_bandes[0]
                if scl_bande.fichier:
                    try:
                        scl_array = load_scl_band(scl_bande.fichier.path)
                        if scl_array is not None:
                            cloud_coverage = get_cloud_coverage(scl_array, strict=strict_cloud_mask)
                            # Filtrer si trop nuageux (plus de 20% par défaut)
                            if cloud_coverage > 20.0:
                                continue
                    except Exception as e:
                        # Si erreur, on continue quand même
                        pass
        
        # Filtrer les bandes trop nuageuses si l'info est présente (méthode ancienne)
        bandes_non_nuageuses = [
            b for b in bandes
            if b.nom_bande != 'SCL' and (not b.metadata or b.metadata.get('cloud_cover', 0) <= 20)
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
    
    # Afficher toutes les classes avec leur nombre d'échantillons
    print(f"\n   Distribution des classes (avant filtrage):")
    sorted_labels = sorted(labels.items(), key=lambda x: x[1], reverse=True)
    for label, count in sorted_labels:
        status = "✓" if count >= min_samples_per_class else "✗"
        print(f"      {status} {label}: {count} échantillons")
    
    # Filtrer les classes avec trop peu d'échantillons
    filtered_labels = {
        label: count for label, count in labels.items()
        if count >= min_samples_per_class
    }
    
    excluded_count = len(labels) - len(filtered_labels)
    if excluded_count > 0:
        excluded_labels = [label for label, count in labels.items() if count < min_samples_per_class]
        print(f"\n   ⚠️  {excluded_count} classe(s) exclue(s) (< {min_samples_per_class} échantillons): {', '.join(excluded_labels)}")
    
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
    
    # Créer le mapping label -> index
    unique_labels = sorted(filtered_labels.keys())
    label_to_idx = {label: idx for idx, label in enumerate(unique_labels)}
    num_classes = len(unique_labels)
    
    print(f"\n   Classes de cultures ({num_classes}):")
    for label, idx in sorted(label_to_idx.items(), key=lambda x: x[1]):  # Trier par index
        count = filtered_labels[label]
        print(f"      {idx}: {label} ({count} échantillons)")
    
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
    
    # Déterminer le chemin du fichier JSON des dates si non fourni
    if dates_json_path is None:
        from pathlib import Path
        dates_json_path = str(Path(__file__).parent.parent / 'api' / 'data' / 'codes_cultures_dates.json')
    
    # Créer les datasets (mode apprentissage : filtrer par période semis-récolte)
    train_dataset = SentinelDatasetFromDB(
        train_analyses,
        num_classes=num_classes,
        label_to_idx=label_to_idx,
        max_timesteps=max_timesteps,
        use_agronomic_indices=use_agronomic_indices,
        use_phenological_features=use_phenological_features,
        dates_json_path=dates_json_path,
        filter_by_crop_period=True,  # Filtrer selon période semis-récolte ±1 mois
        use_scl_mask=use_scl_mask,
        strict_cloud_mask=strict_cloud_mask,
    )
    
    val_dataset = SentinelDatasetFromDB(
        val_analyses,
        num_classes=num_classes,
        label_to_idx=label_to_idx,
        max_timesteps=max_timesteps,
        use_agronomic_indices=use_agronomic_indices,
        use_phenological_features=use_phenological_features,
        dates_json_path=dates_json_path,
        filter_by_crop_period=True,  # Filtrer selon période semis-récolte ±1 mois
        use_scl_mask=use_scl_mask,
        strict_cloud_mask=strict_cloud_mask,
    )
    
    test_dataset = SentinelDatasetFromDB(
        test_analyses,
        num_classes=num_classes,
        label_to_idx=label_to_idx,
        max_timesteps=max_timesteps,
        use_agronomic_indices=use_agronomic_indices,
        use_phenological_features=use_phenological_features,
        dates_json_path=dates_json_path,
        filter_by_crop_period=True,  # Filtrer selon période semis-récolte ±1 mois
        use_scl_mask=use_scl_mask,
        strict_cloud_mask=strict_cloud_mask,
    )
    
    return train_dataset, val_dataset, test_dataset, num_classes, label_to_idx


def create_model(model_type, num_classes, num_bands=10, num_timesteps=20, **kwargs):
    """
    Crée un modèle selon le type spécifié
    
    Args:
        model_type: 'transformer' ou 'vit'
        num_classes: Nombre de classes
        num_bands: Nombre de bandes spectrales
        num_timesteps: Nombre de timesteps
    """
    # Filtrer les kwargs pour ne garder que ceux acceptés par le modèle
    # Exclure les paramètres de préparation des données
    excluded_params = {'min_samples_per_class', 'annee', 'min_bandes_per_analyse'}
    model_kwargs = {k: v for k, v in kwargs.items() if k not in excluded_params}
    
    if model_type == 'transformer':
        model = TimeSeriesTransformer(
            num_classes=num_classes,
            num_bands=num_bands,
            num_timesteps=num_timesteps,
            **model_kwargs
        )
    elif model_type == 'vit':
        model = TemporalViT(
            num_classes=num_classes,
            num_bands=num_bands,
            num_timesteps=num_timesteps,
            **model_kwargs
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
    max_timesteps=50,  # Augmenté de 20 à 50
    min_bandes_per_analyse=5,
    hub_repo=None,
    push_to_hub=False,
    use_agronomic_indices=True,
    use_phenological_features=True,
    dates_json_path=None,
    use_scl_mask=True,
    strict_cloud_mask=True,
    annee=None,  # Filtrer par année spécifique (None = toutes les années)
    resume_from_checkpoint=None,  # Chemin vers un checkpoint ou True pour reprendre depuis le dernier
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
        hub_repo: Nom du repo HuggingFace (optionnel)
        push_to_hub: Si True, upload le modèle au Hub après entraînement
    """
    print("🚀 Démarrage de l'entraînement IDCultures")
    print("=" * 60)
    
    # Préparer les datasets
    train_dataset, val_dataset, test_dataset, num_classes, label_to_idx = prepare_datasets(
        min_bandes_per_analyse=min_bandes_per_analyse,
        max_timesteps=max_timesteps,
        use_agronomic_indices=use_agronomic_indices,
        use_phenological_features=use_phenological_features,
        dates_json_path=dates_json_path,
        use_scl_mask=use_scl_mask,
        strict_cloud_mask=strict_cloud_mask,
        annee=annee,
        min_samples_per_class=kwargs.get('min_samples_per_class', 5),
    )
    
    # Créer le modèle
    print(f"\n🏗️  Création du modèle ({model_type})...")
    # Calculer dynamiquement le nombre de channels
    from ml.utils.agronomic_indices import get_default_indices_list
    num_base_bands = 10  # B02, B03, B04, B05, B06, B07, B08, B08A, B11, B12
    if use_agronomic_indices:
        num_indices = len(get_default_indices_list())
        num_channels = num_base_bands + num_indices
        print(f"   Channels: {num_base_bands} bandes + {num_indices} indices = {num_channels} total")
    else:
        num_channels = num_base_bands
        print(f"   Channels: {num_base_bands} bandes (sans indices)")
    
    model = create_model(
        model_type=model_type,
        num_classes=num_classes,
        num_bands=num_channels,  # Utiliser le nombre dynamique de channels
        num_timesteps=max_timesteps,
        **kwargs
    )
    
    # Déplacer le modèle sur le device approprié (MPS si disponible)
    if hasattr(torch.backends, 'mps') and torch.backends.mps.is_available():
        device = torch.device('mps')
        model = model.to(device)
        print(f"   ✅ Modèle déplacé sur MPS (Apple GPU)")
    elif torch.cuda.is_available():
        device = torch.device('cuda')
        model = model.to(device)
        print(f"   ✅ Modèle déplacé sur CUDA")
    else:
        device = torch.device('cpu')
        print(f"   ⚠️  Modèle sur CPU (pas de GPU disponible)")
    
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
        warmup_steps=50,
        logging_dir=f"{output_dir}/logs",
        logging_steps=10,
        logging_first_step=True,
        eval_strategy="steps",
        eval_steps=200,
        save_steps=200,
        save_total_limit=3,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        fp16=torch.cuda.is_available(),  # Utiliser fp16 si CUDA disponible (MPS ne supporte pas fp16)
        push_to_hub=push_to_hub and hub_repo is not None,
        hub_model_id=hub_repo if push_to_hub else None,
        report_to=["tensorboard"],
        max_grad_norm=1.0,  # Clip gradient renforcé pour éviter les explosions (augmenté de 0.5)
        dataloader_num_workers=0,  # 0 pour éviter les problèmes avec Django DB dans les workers
    )
    
    # Créer le trainer avec callback pour sauvegarder label_to_idx
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=train_dataset,
        eval_dataset=val_dataset,
        compute_metrics=compute_metrics,
        callbacks=[
            EarlyStoppingCallback(early_stopping_patience=3),
            SaveLabelMappingCallback(label_to_idx),
        ],
    )
    
    # Détecter le device réellement utilisé
    # Vérifier d'abord le device du modèle
    try:
        model_device = next(model.parameters()).device
        if 'mps' in str(model_device):
            device_name = 'MPS (Apple GPU)'
        elif 'cuda' in str(model_device):
            device_name = 'CUDA'
        else:
            device_name = 'CPU'
    except:
        # Fallback : vérifier directement avec torch
        if torch.cuda.is_available():
            device_name = 'CUDA'
        elif hasattr(torch.backends, 'mps') and torch.backends.mps.is_available():
            device_name = 'MPS (Apple GPU)'
        else:
            device_name = 'CPU'
    
    # Lancer l'entraînement
    print(f"\n🎯 Paramètres d'entraînement:")
    print(f"   Epochs: {num_epochs}")
    print(f"   Batch size: {batch_size}")
    print(f"   Learning rate: {learning_rate}")
    print(f"   Max timesteps: {max_timesteps}")
    print(f"   Device: {device_name}")
    
    # Vérifier que MPS est bien utilisé si disponible
    if hasattr(torch.backends, 'mps') and torch.backends.mps.is_available():
        print(f"   ✅ MPS disponible et construit: {torch.backends.mps.is_built()}")
        if 'mps' in device_name.lower():
            print(f"   ✅ Modèle sur MPS (Apple GPU)")
        else:
            print(f"   ⚠️  MPS disponible mais modèle sur {device_name}")
    
    # Gérer la reprise depuis un checkpoint
    checkpoint_path = None
    if resume_from_checkpoint:
        if resume_from_checkpoint is True:
            # Chercher le dernier checkpoint dans output_dir
            import glob
            checkpoints = glob.glob(os.path.join(output_dir, "checkpoint-*"))
            if checkpoints:
                # Trier par numéro de checkpoint (le plus récent)
                checkpoints.sort(key=lambda x: int(x.split("-")[-1]))
                checkpoint_path = checkpoints[-1]
                print(f"\n🔄 Reprise depuis le dernier checkpoint: {checkpoint_path}")
            else:
                print(f"\n⚠️  Aucun checkpoint trouvé dans {output_dir}, démarrage depuis le début")
        elif isinstance(resume_from_checkpoint, str):
            # Chemin spécifique vers un checkpoint
            if os.path.exists(resume_from_checkpoint):
                checkpoint_path = resume_from_checkpoint
                print(f"\n🔄 Reprise depuis le checkpoint: {checkpoint_path}")
            else:
                print(f"\n⚠️  Checkpoint non trouvé: {resume_from_checkpoint}")
                print(f"   Démarrage depuis le début")
    
    print(f"\n🏃 Démarrage de l'entraînement...")
    trainer.train(resume_from_checkpoint=checkpoint_path)
    
    # Évaluer sur le test set
    print(f"\n📊 Évaluation sur le test set...")
    test_results = trainer.evaluate(test_dataset)
    print(f"   Test accuracy: {test_results.get('eval_accuracy', 0):.4f}")
    print(f"   Test F1: {test_results.get('eval_f1', 0):.4f}")
    
    # Sauvegarder le modèle final
    final_model_path = os.path.join(output_dir, "final_model")
    trainer.save_model(final_model_path)
    print(f"\n✅ Modèle sauvegardé dans {final_model_path}")
    
    # Sauvegarder le mapping label_to_idx
    import json
    label_mapping_path = os.path.join(final_model_path, "label_to_idx.json")
    with open(label_mapping_path, 'w') as f:
        json.dump(label_to_idx, f, indent=2)
    print(f"✅ Mapping label->index sauvegardé dans {label_mapping_path}")
    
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
    parser.add_argument('--max-timesteps', type=int, default=50,
                       help='Nombre maximum de timesteps')
    parser.add_argument('--no-agronomic-indices', action='store_true',
                       help='Désactiver les indices agronomiques')
    parser.add_argument('--no-phenological-features', action='store_true',
                       help='Désactiver les features phénologiques')
    parser.add_argument('--no-scl-mask', action='store_true',
                       help='Désactiver le masque SCL pour les nuages')
    parser.add_argument('--loose-cloud-mask', action='store_true',
                       help='Utiliser un masque de nuages moins strict (mode prédiction)')
    parser.add_argument('--min-bandes', type=int, default=5,
                       help='Nombre minimum de bandes par analyse')
    parser.add_argument('--annee', type=int, default=None,
                       help='Filtrer les données par année spécifique (ex: 2021, 2022). None = toutes les années')
    parser.add_argument('--min-samples-per-class', type=int, default=5,
                       help='Nombre minimum d\'échantillons par classe (défaut: 5)')
    parser.add_argument('--hub-repo', type=str, default=None,
                       help='Nom du repo HuggingFace (ex: username/idcultures-model)')
    parser.add_argument('--push-to-hub', action='store_true',
                       help='Upload le modèle au Hub après entraînement')
    parser.add_argument('--resume-from-checkpoint', type=str, default=None,
                       help='Reprendre depuis un checkpoint. Utilisez "auto" pour reprendre depuis le dernier checkpoint dans output_dir, ou un chemin spécifique (ex: ./models/checkpoints/checkpoint-400)')
    
    args = parser.parse_args()
    
    # Configurer le token HuggingFace si nécessaire
    if args.push_to_hub or args.hub_repo:
        token = HFConfig.get_token()
        if not token:
            print("⚠️  Token HuggingFace non trouvé. Utilisez HUGGINGFACE_TOKEN ou --hub-repo")
            if args.push_to_hub:
                print("   Upload au Hub désactivé.")
                args.push_to_hub = False
    
    # Gérer resume_from_checkpoint
    resume_from_checkpoint = None
    if args.resume_from_checkpoint:
        if args.resume_from_checkpoint.lower() == 'auto':
            resume_from_checkpoint = True  # True = cherche automatiquement le dernier checkpoint
        else:
            resume_from_checkpoint = args.resume_from_checkpoint  # Chemin spécifique
    
    train(
        model_type=args.model_type,
        output_dir=args.output_dir,
        num_epochs=args.num_epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        max_timesteps=args.max_timesteps,
        min_bandes_per_analyse=args.min_bandes,
        hub_repo=args.hub_repo,
        push_to_hub=args.push_to_hub,
        use_agronomic_indices=not args.no_agronomic_indices,
        use_phenological_features=not args.no_phenological_features,
        use_scl_mask=not args.no_scl_mask,
        strict_cloud_mask=not args.loose_cloud_mask,
        annee=args.annee,
        min_samples_per_class=args.min_samples_per_class,
        resume_from_checkpoint=resume_from_checkpoint,
    )


if __name__ == '__main__':
    main()

