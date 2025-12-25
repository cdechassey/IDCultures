# Test du système de stockage des indices en TIFF

Ce script teste le système de stockage et de chargement des indices agronomiques depuis les fichiers TIFF.

## Utilisation

```bash
python test_indices_tiff.py
```

## Ce que le script teste

### Test 1: Téléchargement des bandes et création des indices
- Crée une petite zone de test (1km x 1km dans le sud de la France)
- Télécharge les bandes Sentinel pour cette zone
- Vérifie que les fichiers TIFF d'indices sont créés automatiquement
- Vérifie que les enregistrements `IndiceSentinel` sont créés dans la base de données

### Test 2: Chargement des indices depuis les TIFF
- Charge les indices depuis les fichiers TIFF créés
- Vérifie que tous les indices attendus sont présents
- Affiche les statistiques de chaque indice (min, max, mean)

### Test 3: Comparaison indices calculés vs chargés
- Calcule les indices à partir des bandes spectrales
- Charge les indices depuis le fichier TIFF
- Compare les deux pour vérifier qu'ils correspondent
- Affiche les différences et valide que tout est cohérent

## Résultats attendus

Si tout fonctionne correctement, vous devriez voir :
- ✅ Tous les tests passent
- Les fichiers TIFF d'indices sont créés dans `media/indices_sentinel/`
- Les enregistrements `IndiceSentinel` sont créés dans la base de données
- Les indices chargés depuis les TIFF correspondent aux indices calculés

## Notes

- Le test utilise une petite zone pour minimiser le temps de téléchargement
- La zone est située dans le sud de la France (région de Toulouse)
- Le test télécharge les données pour l'année 2024 (ou l'année courante si 2024 n'est pas encore disponible)
- Les fichiers sont sauvegardés dans le répertoire `media/` configuré dans Django


