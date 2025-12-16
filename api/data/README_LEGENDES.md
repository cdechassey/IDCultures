# Utilisation des Légendes de Cultures RPG

Ce document explique comment utiliser le fichier JSON des légendes officielles des cultures du Registre Parcellaire Graphique (RPG).

## Fichier de données

Le fichier `legendes_cultures_rpg.json` contient les 143 codes de culture officiels avec leurs informations complètes :
- Code de culture (ex: "AVP", "BTH", "CZH")
- Libellé officiel (ex: "Avoine de printemps")
- Description complète
- Catégorie (Céréale, Oléagineux, Légumineuse, etc.)
- Chapitre et catégorie écorégime

## Utilisation dans le code Python/Django

### 1. Utilisation via les utilitaires

```python
from api.utils_cultures import get_cultures_loader, get_libelle_culture_complet

# Charger le loader (singleton, chargé une seule fois)
loader = get_cultures_loader()

# Récupérer le libellé complet avec code et nom développé
libelle = get_libelle_culture_complet("AVP")
# Retourne: "AVP - Avoine de printemps"

# Récupérer les informations complètes d'une culture
culture_info = loader.get_culture("AVP")
# Retourne un dictionnaire avec toutes les informations

# Récupérer juste le libellé
libelle_simple = loader.get_libelle("AVP")
# Retourne: "Avoine de printemps"

# Récupérer la catégorie
categorie = loader.get_categorie("AVP")
# Retourne: "Céréale"
```

### 2. Utilisation dans les Serializers

Les serializers Django enrichissent automatiquement les données avec les libellés complets :

- `TelepacParcelleSerializer` : Ajoute `libelle_culture_complet` et `culture_officielle`
- `AnalyseCultureSerializer` : Ajoute `libelle_culture_complet` et `culture_officielle`

**Format du libellé complet** : `"CODE - Nom développé"` (ex: `"AVP - Avoine de printemps"`)

### 3. Exemple de réponse API

```json
{
  "code_parcelle": "123456",
  "code_culture": "AVP",
  "libelle_culture": "Avoine de printemps",
  "libelle_culture_complet": "AVP - Avoine de printemps",
  "culture_officielle": {
    "code": "AVP",
    "libelle": "Avoine de printemps",
    "description": "Avoine de printemps - CÉRÉALES ET PSEUDO-CÉRÉALES",
    "categorie": "Céréale",
    "nom_chapitre": "CÉRÉALES ET PSEUDO-CÉRÉALES",
    "categorie_ecoregime": "TA - Céréales de printemps"
  }
}
```

## Utilisation dans le frontend (JavaScript)

Le frontend peut utiliser directement le champ `libelle_culture_complet` qui contient déjà le format "CODE - Nom développé".

```javascript
// Exemple d'utilisation dans le frontend
const parcelle = {
  code_culture: "AVP",
  libelle_culture_complet: "AVP - Avoine de printemps"
};

// Afficher le libellé complet
console.log(parcelle.libelle_culture_complet);
// Affiche: "AVP - Avoine de printemps"
```

## Méthodes disponibles dans CulturesRPGLoader

- `get_culture(code)` : Retourne toutes les informations d'une culture
- `get_libelle(code)` : Retourne le libellé officiel
- `get_description(code)` : Retourne la description complète
- `get_categorie(code)` : Retourne la catégorie
- `get_chapitre(code)` : Retourne le nom du chapitre
- `get_all_codes()` : Retourne la liste de tous les codes
- `get_cultures_by_categorie(categorie)` : Retourne toutes les cultures d'une catégorie
- `search_cultures(query)` : Recherche des cultures par nom ou code
- `enrich_parcelle_data(parcelle_data)` : Enrichit les données d'une parcelle

## Mise à jour des données

Pour mettre à jour les données depuis le fichier `CULTURES.MD` :

```bash
python3 import_cultures.py CULTURES.MD api/data/legendes_cultures_rpg.json
```

## Notes importantes

- Le format `libelle_culture_complet` affiche toujours : `"CODE - Nom développé"`
- Si le code n'est pas trouvé dans les données officielles, le système utilise le libellé existant en fallback
- Les données sont chargées une seule fois au démarrage (singleton pattern)
- Le fichier JSON est encodé en UTF-8 pour supporter les caractères spéciaux



