# Local vs HuggingFace : Ce qui est fait où

## 📍 Vue d'ensemble

Ce document explique ce qui est actuellement fait **en local** vs sur **HuggingFace**, et ce qui pourrait être amélioré.

---

## 🔵 Ce qui est fait EN LOCAL (actuellement)

### 1. **Chargement et préparation des données**
- ✅ **Chargement depuis Django** : Les données sont chargées depuis votre base de données Django (`AnalyseCulture`, `TelepacParcelle`, `BandeSentinel`)
- ✅ **Filtrage des données** : Filtrage des analyses avec parcelles RPG, nombre minimum de bandes, etc.
- ✅ **Split train/val/test** : Division des données en datasets d'entraînement, validation et test
- ✅ **Chargement des images** : Les fichiers de bandes Sentinel sont chargés depuis le système de fichiers local (`media/bandes_sentinel/`)

**Fichiers concernés** :
- `ml/train.py` : `prepare_datasets()`
- `ml/data/dataset_hf.py` : `SentinelDatasetFromDB.__getitem__()`

### 2. **Architecture du modèle**
- ✅ **Modèles personnalisés** : `TimeSeriesTransformer` et `TemporalViT` sont des architectures **créées localement**
- ✅ **Calcul des corrélations** : Le calcul des corrélations temporelles entre bandes est fait **localement**
- ✅ **Logique métier** : Toute la logique spécifique à votre domaine (bandes Sentinel, cultures, etc.)

**Fichiers concernés** :
- `ml/models/huggingface/time_series_transformer.py`
- `ml/models/huggingface/vit_temporal.py`

### 3. **Entraînement**
- ✅ **Exécution de l'entraînement** : L'entraînement se fait **localement** sur votre machine/GPU
- ✅ **Sauvegarde locale** : Les checkpoints et modèles finaux sont sauvegardés **localement** dans `./models/checkpoints/`
- ✅ **Métriques** : Les métriques (accuracy, F1, etc.) sont calculées **localement**

**Fichiers concernés** :
- `ml/train.py` : `train()` fonction

### 4. **Gestion des labels**
- ✅ **Mapping label->index** : Création et sauvegarde locale du mapping `label_to_idx.json`
- ✅ **Source de vérité** : Utilisation des données RPG (`TelepacParcelle`) comme labels

---

## 🟢 Ce qui est fait SUR HUGGINGFACE (actuellement)

### 1. **Bibliothèque Transformers**
- ✅ **Trainer** : Utilisation de `transformers.Trainer` pour l'entraînement (infrastructure HuggingFace)
- ✅ **TrainingArguments** : Configuration de l'entraînement via `TrainingArguments`
- ✅ **Callbacks** : Utilisation de `EarlyStoppingCallback` de HuggingFace

**Fichiers concernés** :
- `ml/train.py` : Import et utilisation de `Trainer`, `TrainingArguments`

### 2. **Modèles pré-entraînés (optionnel)**
- ✅ **ViT pré-entraîné** : `TemporalViT` peut utiliser `google/vit-base-patch16-224` depuis HuggingFace
- ✅ **Feature extractor** : `SentinelFeatureExtractor` utilise des modèles ViT pré-entraînés

**Fichiers concernés** :
- `ml/models/huggingface/vit_temporal.py` : `ViTModel.from_pretrained()`
- `ml/models/huggingface/feature_extractor.py` : `ViTModel.from_pretrained()`

### 3. **Upload des modèles (optionnel)**
- ⚠️ **Upload optionnel** : Les modèles entraînés peuvent être uploadés au Hub HuggingFace avec `--push-to-hub`
- ⚠️ **Pas automatique** : L'upload n'est pas fait par défaut, seulement si `--push-to-hub` est spécifié

**Fichiers concernés** :
- `ml/train.py` : `trainer.push_to_hub()` (ligne 352)

---

## 🟡 Ce qui pourrait être mis sur HuggingFace (améliorations possibles)

### 1. **Dataset HuggingFace** ⭐ RECOMMANDÉ

**Actuellement** : Les données sont chargées depuis Django à chaque fois

**Amélioration** : Créer un dataset HuggingFace (`datasets.Dataset`) et l'uploader au Hub

**Avantages** :
- ✅ Partage facile avec l'équipe
- ✅ Versioning automatique (git-like)
- ✅ Chargement plus rapide (pas besoin de Django)
- ✅ Compatible avec les outils HuggingFace
- ✅ Peut être utilisé par d'autres projets

**Comment faire** :
```python
from datasets import Dataset
from huggingface_hub import HfApi

# Créer le dataset depuis vos données Django
data = []
for analyse in analyses:
    data.append({
        'parcelle_id': analyse.parcelle.code_parcelle,
        'annee': analyse.parcelle.annee,
        'culture': analyse.parcelle.libelle_culture,
        'bandes_paths': [...],  # Chemins des fichiers
    })

dataset = Dataset.from_list(data)
dataset.push_to_hub("username/idcultures-dataset")
```

**Fichiers à créer/modifier** :
- Nouveau : `ml/data/create_hf_dataset.py`
- Modifier : `ml/data/dataset_hf.py` pour supporter le chargement depuis le Hub

---

### 2. **Modèles entraînés sur le Hub** ⭐ RECOMMANDÉ

**Actuellement** : Upload optionnel avec `--push-to-hub`

**Amélioration** : Upload automatique après chaque entraînement réussi

**Avantages** :
- ✅ Sauvegarde cloud automatique
- ✅ Versioning des modèles
- ✅ Partage avec l'équipe
- ✅ Déploiement facile depuis le Hub

**Comment améliorer** :
```python
# Dans ml/train.py, rendre l'upload automatique si hub_repo est défini
if hub_repo:
    print(f"📤 Upload automatique vers {hub_repo}...")
    trainer.push_to_hub()
```

---

### 3. **Configurations de modèles** ⭐ UTILE

**Actuellement** : Les configurations sont dans le code Python

**Amélioration** : Créer des fichiers `config.json` pour chaque architecture et les uploader

**Avantages** :
- ✅ Réutilisabilité
- ✅ Documentation automatique
- ✅ Compatibilité avec les outils HuggingFace

**Comment faire** :
```python
from transformers import AutoConfig

config = AutoConfig.from_dict({
    "num_classes": num_classes,
    "num_bands": 10,
    "num_timesteps": 20,
    "d_model": 256,
    # ...
})
config.push_to_hub("username/idcultures-config")
```

---

### 4. **Métriques d'entraînement** ⭐ UTILE

**Actuellement** : Métriques affichées dans la console et logs locaux

**Amélioration** : Utiliser `report_to="wandb"` ou `report_to="tensorboard"` et uploader les métriques

**Avantages** :
- ✅ Visualisation en ligne
- ✅ Comparaison entre runs
- ✅ Partage avec l'équipe

**Comment faire** :
```python
training_args = TrainingArguments(
    # ...
    report_to="wandb",  # ou "tensorboard"
    run_name="idcultures-training-v1",
)
```

---

### 5. **Modèles pré-entraînés personnalisés** ⭐ AVANCÉ

**Actuellement** : Modèles créés from scratch à chaque fois

**Amélioration** : Fine-tuner un modèle pré-entraîné sur des données similaires et le mettre sur le Hub

**Avantages** :
- ✅ Meilleure performance (transfer learning)
- ✅ Réutilisabilité
- ✅ Partage avec la communauté

**Comment faire** :
1. Fine-tuner un modèle existant (ex: `google/vit-base-patch16-224`)
2. Uploader le modèle fine-tuné
3. Utiliser ce modèle comme base pour vos entraînements

---

### 6. **Inference API** ⭐ AVANCÉ

**Actuellement** : Prédictions faites localement

**Amélioration** : Déployer le modèle sur HuggingFace Spaces avec une API

**Avantages** :
- ✅ Prédictions sans GPU local
- ✅ API REST gratuite
- ✅ Interface web automatique

**Comment faire** :
1. Créer un Space HuggingFace
2. Uploader le modèle
3. Créer une app Gradio/Streamlit pour l'interface

---

## 📊 Tableau récapitulatif

| Composant | Actuellement | Peut être sur HF | Priorité |
|-----------|--------------|------------------|----------|
| **Données** | Local (Django) | ✅ Dataset HF | ⭐⭐⭐ Haute |
| **Modèles entraînés** | Local (optionnel HF) | ✅ Hub automatique | ⭐⭐⭐ Haute |
| **Architecture modèle** | Local | ⚠️ Config HF | ⭐⭐ Moyenne |
| **Métriques** | Local (logs) | ✅ Wandb/TensorBoard | ⭐⭐ Moyenne |
| **Modèles pré-entraînés** | HF (ViT) | ✅ Modèles custom | ⭐ Faible |
| **Inference** | Local | ✅ Spaces API | ⭐ Faible |

---

## 🚀 Plan d'action recommandé

### Phase 1 : Essentiel (à faire maintenant)
1. ✅ **Upload automatique des modèles** : Rendre l'upload automatique si `hub_repo` est défini
2. ✅ **Créer un dataset HuggingFace** : Script pour créer et uploader le dataset

### Phase 2 : Utile (à faire bientôt)
3. ⚠️ **Configurations de modèles** : Créer des configs réutilisables
4. ⚠️ **Métriques Wandb** : Ajouter le tracking des métriques

### Phase 3 : Avancé (optionnel)
5. ⚠️ **Modèles pré-entraînés custom** : Fine-tuner et partager
6. ⚠️ **Inference API** : Déployer sur Spaces

---

## 💡 Exemple concret : Dataset sur HuggingFace

Voici comment créer et utiliser un dataset HuggingFace :

```python
# 1. Créer le dataset
from datasets import Dataset
from ml.data.create_hf_dataset import create_dataset_from_django

dataset = create_dataset_from_django()
dataset.push_to_hub("username/idcultures-dataset")

# 2. Utiliser le dataset
from datasets import load_dataset

dataset = load_dataset("username/idcultures-dataset")
# Plus besoin de Django pour charger les données !
```

**Avantages immédiats** :
- ✅ Partage avec l'équipe
- ✅ Versioning automatique
- ✅ Chargement plus rapide
- ✅ Compatible avec tous les outils HuggingFace

---

## 📝 Notes importantes

1. **Données sensibles** : Si vos données contiennent des informations sensibles, utilisez un repo **privé** sur HuggingFace
2. **Taille des données** : Les datasets HuggingFace supportent de très grandes quantités de données
3. **Coût** : Tout est **gratuit** sur HuggingFace (Hub, Datasets, Spaces)
4. **Versioning** : HuggingFace utilise Git sous le capot, donc vous avez un versioning automatique

---

## 🔗 Ressources

- [HuggingFace Datasets](https://huggingface.co/docs/datasets)
- [HuggingFace Hub](https://huggingface.co/docs/hub)
- [HuggingFace Spaces](https://huggingface.co/docs/hub/spaces)
- [Wandb Integration](https://huggingface.co/docs/transformers/main/en/main_classes/trainer#transformers.TrainingArguments.report_to)

