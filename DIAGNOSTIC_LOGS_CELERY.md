# Diagnostic des logs Celery - Problème identifié

## Résultat de l'analyse des logs

### ✅ Tâche exécutée

La tâche `analyser_zone` **a bien été exécutée** plusieurs fois :
- **5 tâches reçues** le 2025-12-19 à 18:35:39
- Toutes pour la zone ID 37

### ❌ Erreur identifiée

**Toutes les tâches ont échoué** avec la même erreur :

```
Task api.tasks.analyser_zone[...] succeeded in 0.147s: {
    'zone_id': 37, 
    'error': 'Phase 1 échouée: \'Profile default-profile not found in configuration file.\'', 
    'status': 'failed'
}
```

### 🔍 Analyse de l'erreur

1. **Erreur Sentinel Hub** : `Profile default-profile not found in configuration file`
   - Cette erreur se produit dans la **Phase 1** (téléchargement des tuiles)
   - L'erreur se produit très rapidement (0.147 secondes), indiquant un problème de configuration immédiat

2. **Conséquence** :
   - La Phase 1 échoue immédiatement
   - La Phase 2 (création des analyses et bandes) **n'est jamais exécutée**
   - Aucune analyse ni bande n'est créée en base de données

3. **Autres observations dans les logs** :
   - Des téléchargements de tuiles réussis sont visibles (pour d'autres années : 2022, 2023, 2024, 2025)
   - Une erreur API Carto IGN : `"Année Invalide : Valeur uniquement entre 2015 et 2024"` (pour 2025)
   - Les téléchargements semblent fonctionner pour certaines années mais pas pour toutes

## Cause racine

Le problème est une **erreur de configuration Sentinel Hub** :
- Le profil `default-profile` n'est pas trouvé dans le fichier de configuration
- Cela empêche la Phase 1 de se terminer avec succès
- La Phase 2 n'est jamais appelée, donc aucune analyse ni bande n'est créée

## Solution

### Option 1 : Vérifier la configuration Sentinel Hub

Vérifier que le fichier de configuration Sentinel Hub contient bien le profil `default-profile` :

```python
# Vérifier dans api/services.py ou config/settings.py
# Comment le profil Sentinel Hub est configuré
```

### Option 2 : Gérer l'erreur plus gracieusement

Modifier `api/tasks.py` pour gérer cette erreur et permettre à la Phase 2 de s'exécuter même si certaines années échouent :

```python
# Dans analyser_zone_task, ligne ~83
if phase1_result.get('status') != 'completed':
    # Au lieu de retourner immédiatement, essayer de continuer avec les années qui ont réussi
    # ou utiliser les tuiles déjà téléchargées
```

### Option 3 : Vérifier les variables d'environnement

Vérifier que les variables d'environnement Sentinel Hub sont correctement configurées dans Docker :

```bash
docker-compose exec web env | grep SENTINEL
```

## Actions immédiates

1. ✅ **Diagnostic effectué** : Les logs montrent clairement l'erreur
2. ⏳ **À faire** : Vérifier la configuration Sentinel Hub
3. ⏳ **À faire** : Corriger le profil manquant ou gérer l'erreur
4. ⏳ **À faire** : Relancer l'analyse après correction

## Fichiers de diagnostic créés

- `diagnostic_analyses_bandes.py` : Vérifie les analyses et bandes en base
- `diagnostic_parcelles_zones.py` : Vérifie les parcelles et zones
- `verifier_chevauchement_tuiles_parcelles.py` : Vérifie le chevauchement géographique
- `DIAGNOSTIC_COMPLET.md` : Diagnostic initial
- `DIAGNOSTIC_LOGS_CELERY.md` : Ce fichier (analyse des logs)


