# Correction : URL des tuiles avec {z}, {x}, {y}

## Problème identifié

Le frontend envoie des URLs avec `{z}`, `{x}`, `{y}` littéralement (encodées en `%7Bz%7D`, `%7Bx%7D`, `%7By%7D`) au lieu que Leaflet les remplace par les valeurs réelles.

### Cause

`request.build_absolute_uri()` encode les accolades `{` et `}` dans l'URL, transformant `{z}` en `%7Bz%7D`. Leaflet ne peut alors pas reconnaître le template et remplace les placeholders.

## Solution

Modification de `api/serializers.py` pour construire l'URL manuellement sans utiliser `build_absolute_uri()` pour les templates de tuiles :

### Fichiers modifiés

1. **`api/serializers.py`** (lignes ~356-359 et ~92-94) :
   - Remplacer `request.build_absolute_uri(f'/api/bandes/{obj.id}/tuiles/{{z}}/{{x}}/{{y}}.png')`
   - Par construction manuelle : `f'{scheme}://{host}/api/bandes/{obj.id}/tuiles/{{z}}/{{x}}/{{y}}.png'`
   - Cela préserve les accolades `{z}`, `{x}`, `{y}` pour que Leaflet puisse les remplacer

### Format de l'URL

**Avant (encodé)** :
```
http://localhost:8000/api/bandes/16992/tuiles/%7Bz%7D/%7Bx%7D/%7By%7D.png
```

**Après (non encodé)** :
```
http://localhost:8000/api/bandes/16992/tuiles/{z}/{x}/{y}.png
```

### Résultat attendu

Leaflet devrait maintenant pouvoir remplacer `{z}`, `{x}`, `{y}` par les valeurs réelles lors des requêtes de tuiles, par exemple :
- `http://localhost:8000/api/bandes/16992/tuiles/10/512/256.png`

## Vérification

1. Recharger la page frontend
2. Vérifier les logs du navigateur pour voir l'URL non encodée
3. Vérifier que les requêtes de tuiles utilisent des valeurs numériques pour z, x, y


