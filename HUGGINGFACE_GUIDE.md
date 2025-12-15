# Guide complet : Utiliser Hugging Face gratuitement pour IDCultures

## 🎯 Vue d'ensemble

Hugging Face offre plusieurs services **100% gratuits** qui peuvent considérablement accélérer votre projet de détection de cultures :

1. ✅ **Hub** : Stockage illimité de modèles et datasets
2. ✅ **Transformers** : Bibliothèque avec modèles pré-entraînés
3. ✅ **Datasets** : Gestion efficace de grandes datasets
4. ✅ **Spaces** : Déploiement gratuit d'applications ML
5. ✅ **Inference API** : API gratuite pour certains modèles

## 📦 Installation

```bash
pip install transformers datasets accelerate torch torchvision huggingface_hub
```

Ajoutez à votre `requirements.txt` :
```
transformers>=4.35.0
datasets>=2.14.0
accelerate>=0.24.0
torch>=2.0.0
torchvision>=0.15.0
huggingface_hub>=0.19.0
```

## 🔑 Configuration initiale

### 1. Créer un compte Hugging Face (gratuit)

1. Allez sur https://huggingface.co/join
2. Créez un compte (gratuit)
3. Allez dans Settings > Access Tokens
4. Créez un nouveau token (lecture/écriture)

### 2. Configurer le token dans votre projet

**Option A : Variable d'environnement (recommandé)**

```bash
export HUGGINGFACE_TOKEN="votre_token_ici"
```

Ou dans votre `.env` :
```env
HUGGINGFACE_TOKEN=votre_token_ici
```

**Option B : Dans le code**

```python
from huggingface_hub import login
login(token="votre_token")
```

## 🚀 Cas d'usage pour IDCultures

### Cas 1 : Utiliser un Vision Transformer pré-entraîné

**Avantage** : Modèle déjà entraîné sur ImageNet, transfer learning rapide

```python
from ml.models.huggingface import TemporalViT

# Créer un modèle avec ViT pré-entraîné
model = TemporalViT(
    num_classes=20,  # Nombre de cultures
    num_bands=12,
    num_timesteps=20,
    use_pretrained=True,  # Utilise google/vit-base-patch16-224
    freeze_backbone=False  # Fine-tuning complet
)
```

**Modèles disponibles gratuitement** :
- `google/vit-base-patch16-224` (recommandé)
- `google/vit-large-patch16-224` (plus gros, plus performant)
- `microsoft/convnext-base` (alternative)

### Cas 2 : Extraire des features pour Random Forest

**Avantage** : Créer des features de qualité sans entraîner un modèle complet

```python
from ml.models.huggingface import SentinelFeatureExtractor

# Créer l'extracteur
extractor = SentinelFeatureExtractor(
    model_name="google/vit-base-patch16-224"
)

# Extraire les features pour une série temporelle
features = extractor.extract_temporal_features(
    temporal_images,  # (N, T, bands, H, W)
    aggregation="mean"
)

# Utiliser avec scikit-learn
from sklearn.ensemble import RandomForestClassifier
clf = RandomForestClassifier(n_estimators=100)
clf.fit(features_train, labels_train)
```

### Cas 3 : Stocker vos modèles sur le Hub

**Avantage** : Versioning automatique, partage avec l'équipe, sauvegarde cloud

```python
from ml.training.trainer_hf import CultureTrainer

trainer = CultureTrainer(
    model=model,
    train_dataset=train_dataset,
    val_dataset=val_dataset,
    num_classes=20,
    hub_repo="votre-username/idcultures-model",  # Votre repo
    hub_token=os.getenv("HUGGINGFACE_TOKEN")
)

# Entraîner et upload automatique
trainer.train(
    num_epochs=10,
    push_to_hub=True  # Upload automatique après entraînement
)
```

**Créer un repo sur le Hub** :
1. Allez sur https://huggingface.co/new
2. Choisissez "Model"
3. Nommez-le (ex: `idcultures-model`)
4. Choisissez public ou privé (gratuit dans les deux cas)

### Cas 4 : Charger un modèle depuis le Hub

```python
from ml.models.huggingface import TemporalViT
from huggingface_hub import hf_hub_download
import torch

# Télécharger le modèle
model_path = hf_hub_download(
    repo_id="votre-username/idcultures-model",
    filename="pytorch_model.bin"
)

# Charger le modèle
model = TemporalViT(num_classes=20)
model.load_state_dict(torch.load(model_path))
model.eval()
```

### Cas 5 : Utiliser l'Inference API (gratuit pour certains modèles)

**Avantage** : Prédictions sans GPU local

```python
from huggingface_hub import InferenceClient

client = InferenceClient()

# Utiliser un modèle de classification d'images
result = client.image_classification(
    "path/to/image.png",
    model="google/vit-base-patch16-224"
)
```

### Cas 6 : Déployer une démo sur Spaces (gratuit)

**Avantage** : Interface web automatique, API gratuite

1. Créez un repo Space : https://huggingface.co/new-space
2. Choisissez "Gradio" ou "Streamlit"
3. Uploadez votre code

**Exemple avec Gradio** :

```python
# app.py pour votre Space
import gradio as gr
from ml.models.huggingface import TemporalViT
import torch

model = TemporalViT.from_pretrained("votre-username/idcultures-model")

def predict_culture(image):
    # Votre logique de prédiction
    prediction = model.predict(image)
    return prediction

gr.Interface(
    fn=predict_culture,
    inputs=gr.Image(type="numpy"),
    outputs=gr.Label(num_top_classes=5)
).launch()
```

## 📊 Workflow recommandé

### Phase 1 : Baseline avec features extraites

```python
# 1. Extraire des features avec ViT pré-entraîné
extractor = SentinelFeatureExtractor()
features_train, labels_train = extractor.extract_features_for_training(train_data)

# 2. Entraîner Random Forest
from sklearn.ensemble import RandomForestClassifier
clf = RandomForestClassifier()
clf.fit(features_train, labels_train)

# 3. Évaluer
accuracy = clf.score(features_test, labels_test)
```

### Phase 2 : Fine-tuning d'un modèle pré-entraîné

```python
# 1. Créer le modèle avec backbone pré-entraîné
model = TemporalViT(
    num_classes=20,
    use_pretrained=True,
    freeze_backbone=False  # Fine-tuning
)

# 2. Entraîner avec Hugging Face Trainer
trainer = CultureTrainer(model, train_dataset, val_dataset)
trainer.train(num_epochs=10, push_to_hub=True)

# 3. Le modèle est automatiquement sauvegardé sur le Hub
```

### Phase 3 : Déploiement

```python
# 1. Charger depuis le Hub en production
model = TemporalViT.from_pretrained("votre-username/idcultures-model")

# 2. Utiliser pour les prédictions
predictions = model.predict_proba(new_data)
```

## 🎁 Services gratuits disponibles

### Hub (Stockage)
- ✅ Stockage illimité de modèles (gratuit)
- ✅ Stockage illimité de datasets (gratuit)
- ✅ Versioning automatique (git-like)
- ✅ API REST gratuite
- ✅ Repos publics ou privés (gratuit)

### Inference API
- ✅ Gratuit pour les modèles publics
- ✅ Rate limit généreux (gratuit)
- ✅ Pas besoin de GPU local

### Spaces
- ✅ Déploiement gratuit d'applications
- ✅ GPU gratuit (limité mais suffisant)
- ✅ API automatique
- ✅ Domaine personnalisé (gratuit)

### Transformers
- ✅ Bibliothèque open-source
- ✅ Modèles pré-entraînés gratuits
- ✅ Fine-tuning gratuit
- ✅ Documentation complète

## 💡 Conseils pour optimiser l'utilisation gratuite

1. **Utilisez des modèles pré-entraînés** : Économisez du temps et des ressources
2. **Freeze le backbone au début** : Fine-tuning progressif
3. **Utilisez la précision mixte (fp16)** : 2x plus rapide, moins de mémoire
4. **Uploadez vos modèles** : Sauvegarde cloud gratuite
5. **Partagez vos datasets** : Contribuez à la communauté

## 🔗 Ressources utiles

- **Documentation Transformers** : https://huggingface.co/docs/transformers
- **Hub** : https://huggingface.co/docs/hub
- **Spaces** : https://huggingface.co/docs/hub/spaces
- **Modèles de vision** : https://huggingface.co/models?pipeline_tag=image-classification
- **Modèles temporels** : https://huggingface.co/models?pipeline_tag=time-series-forecasting

## 🚨 Limitations du plan gratuit

- **Inference API** : Rate limit (mais généreux)
- **Spaces GPU** : Temps limité par jour (mais suffisant pour la démo)
- **Hub** : Aucune limitation de stockage

## 📝 Exemple complet d'intégration

Voir `ml/examples/example_hf_usage.py` pour des exemples complets d'utilisation.

## 🎯 Prochaines étapes

1. ✅ Installer les dépendances Hugging Face
2. ✅ Créer un compte et obtenir un token
3. ✅ Tester l'extraction de features
4. ✅ Entraîner un premier modèle avec fine-tuning
5. ✅ Uploader le modèle sur le Hub
6. ✅ Déployer une démo sur Spaces

Bon courage avec votre projet ! 🚀





















