"""
Exemples d'utilisation de Hugging Face pour IDCultures
"""
import sys
import os

# Ajouter le chemin du projet
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from ml.models.huggingface import TemporalViT, TimeSeriesTransformer, SentinelFeatureExtractor
from ml.data.dataset_hf import SentinelDatasetFromDB
from ml.training.trainer_hf import CultureTrainer
from ml.utils.hf_config import HFConfig
from api.models import AnalyseCulture, TelepacParcelle
from django.conf import settings
import django

# Initialiser Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()


def example_1_extract_features():
    """
    Exemple 1: Extraire des features avec un modèle pré-entraîné
    Utile pour créer des features avant classification avec Random Forest
    """
    print("=== Exemple 1: Extraction de features ===")
    
    # Créer l'extracteur
    extractor = SentinelFeatureExtractor(
        model_name="google/vit-base-patch16-224"
    )
    
    # Charger quelques analyses depuis la DB
    analyses = AnalyseCulture.objects.filter(
        libelle_culture__isnull=False
    )[:10]
    
    # Préparer les données
    parcelles_data = []
    for analyse in analyses:
        # Récupérer les bandes (simplifié)
        bandes = analyse.bandes.all()[:5]  # 5 timesteps max
        
        # Créer un array numpy (simplifié)
        # En réalité, il faudrait charger les images depuis les fichiers
        bandes_array = None  # À implémenter selon votre structure
        
        if bandes_array is not None:
            parcelles_data.append({
                'bandes': bandes_array,
                'label': analyse.libelle_culture
            })
    
    # Extraire les features
    if parcelles_data:
        features, labels = extractor.extract_temporal_features(
            parcelles_data[0]['bandes'],
            aggregation="mean"
        )
        print(f"Features extraites: shape {features.shape}")
        print(f"Label: {labels}")


def example_2_train_temporal_vit():
    """
    Exemple 2: Entraîner un TemporalViT avec Hugging Face
    """
    print("\n=== Exemple 2: Entraînement TemporalViT ===")
    
    # Récupérer les analyses depuis la DB
    analyses = AnalyseCulture.objects.filter(
        libelle_culture__isnull=False,
        bandes__isnull=False
    ).distinct()[:100]  # Limiter pour l'exemple
    
    # Créer le mapping label -> index
    labels = set(a.libelle_culture for a in analyses if a.libelle_culture)
    label_to_idx = {label: idx for idx, label in enumerate(sorted(labels))}
    num_classes = len(label_to_idx)
    
    print(f"Nombre de classes: {num_classes}")
    print(f"Labels: {list(label_to_idx.keys())[:10]}...")
    
    # Créer les datasets
    train_size = int(0.8 * len(analyses))
    train_analyses = analyses[:train_size]
    val_analyses = analyses[train_size:]
    
    train_dataset = SentinelDatasetFromDB(
        train_analyses,
        num_classes=num_classes,
        label_to_idx=label_to_idx,
        max_timesteps=10
    )
    
    val_dataset = SentinelDatasetFromDB(
        val_analyses,
        num_classes=num_classes,
        label_to_idx=label_to_idx,
        max_timesteps=10
    )
    
    # Créer le modèle
    model = TemporalViT(
        num_classes=num_classes,
        num_bands=10,
        num_timesteps=10,
        use_pretrained=True,
        freeze_backbone=False  # Fine-tuning complet
    )
    
    # Créer le trainer
    trainer = CultureTrainer(
        model=model,
        train_dataset=train_dataset,
        val_dataset=val_dataset,
        num_classes=num_classes,
        output_dir="./models/checkpoints/temporal_vit",
        hub_repo=HFConfig.HUB_REPO_MODEL if HFConfig.get_token() else None,
        hub_token=HFConfig.get_token()
    )
    
    # Lancer l'entraînement (commenté pour éviter de lancer par erreur)
    # trainer.train(
    #     num_epochs=5,
    #     batch_size=8,
    #     learning_rate=2e-5,
    #     push_to_hub=True
    # )
    
    print("✅ Trainer créé (entraînement commenté)")


def example_3_load_from_hub():
    """
    Exemple 3: Charger un modèle depuis le Hub Hugging Face
    """
    print("\n=== Exemple 3: Chargement depuis le Hub ===")
    
    # Exemple: charger un modèle depuis votre repo
    repo_name = "your-username/idcultures-model"
    
    try:
        from huggingface_hub import hf_hub_download
        
        # Télécharger le modèle
        model_path = hf_hub_download(
            repo_id=repo_name,
            filename="pytorch_model.bin",
            token=HFConfig.get_token()
        )
        
        print(f"✅ Modèle téléchargé depuis {repo_name}")
        print(f"   Chemin: {model_path}")
        
        # Charger le modèle
        # model = TemporalViT(num_classes=10)
        # model.load_state_dict(torch.load(model_path))
        # model.eval()
        
    except Exception as e:
        print(f"⚠️ Erreur lors du téléchargement: {e}")
        print("   (Normal si le repo n'existe pas encore)")


def example_4_upload_dataset():
    """
    Exemple 4: Uploader un dataset vers le Hub
    """
    print("\n=== Exemple 4: Upload de dataset ===")
    
    from datasets import Dataset
    from huggingface_hub import HfApi, create_repo
    
    # Créer un dataset simple depuis vos données
    analyses = AnalyseCulture.objects.filter(
        libelle_culture__isnull=False
    )[:100]
    
    # Préparer les données (simplifié)
    data = []
    for analyse in analyses:
        data.append({
            'parcelle_id': analyse.parcelle.code_parcelle if analyse.parcelle else '',
            'culture': analyse.libelle_culture,
            'annee': analyse.annee,
        })
    
    # Créer le dataset Hugging Face
    dataset = Dataset.from_list(data)
    
    # Upload au Hub (commenté pour éviter l'upload accidentel)
    # repo_name = HFConfig.HUB_REPO_DATASET
    # 
    # try:
    #     create_repo(repo_name, token=HFConfig.get_token(), exist_ok=True)
    #     dataset.push_to_hub(repo_name, token=HFConfig.get_token())
    #     print(f"✅ Dataset uploadé vers {repo_name}")
    # except Exception as e:
    #     print(f"⚠️ Erreur: {e}")
    
    print(f"✅ Dataset créé avec {len(dataset)} échantillons")
    print(f"   (Upload commenté)")


if __name__ == "__main__":
    print("🚀 Exemples d'utilisation de Hugging Face pour IDCultures\n")
    
    # Exemple 1: Extraction de features
    # example_1_extract_features()
    
    # Exemple 2: Entraînement
    # example_2_train_temporal_vit()
    
    # Exemple 3: Chargement depuis le Hub
    example_3_load_from_hub()
    
    # Exemple 4: Upload de dataset
    # example_4_upload_dataset()
    
    print("\n✅ Exemples terminés!")





















