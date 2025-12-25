# Diagnostic complet : Analyses et bandes non créées

## Problème identifié

**Aucune analyse et aucune bande n'est créée en base de données.**

### Diagnostic effectué

1. **Vérification des données en base :**
   - ✅ 1 zone (ID 37)
   - ✅ 12 parcelles (4 pour 2022, 4 pour 2023, 4 pour 2024)
   - ❌ 0 analyses
   - ❌ 0 bandes

2. **Vérification du chevauchement géographique :**
   - ✅ Toutes les tuiles téléchargées (573) chevauchent les parcelles
   - ✅ Toutes les parcelles sont chevauchées par au moins une tuile

3. **Problème identifié dans le code :**

   **Dans `api/tasks.py` ligne 97 :**
   ```python
   parcelles_qs = TelepacParcelle.objects.filter(
       geometry__intersects=zone.geometry, 
       annee=annee  # ⚠️ Filtre strict par année
   )
   ```

   **Si `parcelles_ids` est vide (ligne 106-120) :**
   ```python
   if not parcelles_ids:
       return {
           'zone_id': zone_id,
           'analyses_count': 0,
           'analyses_ids': [],
           'status': 'completed',
           'message': 'Aucune parcelle enregistrée dans la base de données'
       }
   ```
   
   **Conséquence :** Si l'année demandée ne correspond pas aux années des parcelles en base, aucune analyse n'est créée.

## Causes possibles

1. **Année incorrecte :** La tâche `analyser_zone_task` est appelée avec une année qui n'a pas de parcelles (ex: 2025)
2. **Tâche non exécutée :** La tâche n'a pas été lancée ou a échoué silencieusement
3. **Erreur dans la Phase 1 :** Si la Phase 1 (téléchargement des tuiles) échoue, la Phase 2 n'est pas exécutée

## Solution recommandée

### Option 1 : Vérifier l'année utilisée

Vérifier quelle année est passée lors de l'appel à `analyser_zone_task`. Si c'est 2025, il n'y a pas de parcelles pour cette année.

### Option 2 : Modifier le filtre pour être plus permissif

Si on veut analyser toutes les parcelles qui intersectent la zone, indépendamment de l'année :

```python
# Récupérer toutes les parcelles qui intersectent, puis filtrer par année si nécessaire
parcelles_qs = TelepacParcelle.objects.filter(geometry__intersects=zone.geometry)
if annee:
    parcelles_qs = parcelles_qs.filter(annee=annee)
parcelles_ids = list(parcelles_qs.values_list('id', flat=True))
```

### Option 3 : Créer les analyses même si aucune parcelle n'est trouvée pour l'année demandée

Si on veut analyser les parcelles des années disponibles même si l'année demandée n'a pas de parcelles :

```python
if not parcelles_ids:
    # Essayer sans filtre d'année
    parcelles_qs = TelepacParcelle.objects.filter(geometry__intersects=zone.geometry)
    parcelles_ids = list(parcelles_qs.values_list('id', flat=True))
    if parcelles_ids:
        print(f"⚠ Aucune parcelle pour l'année {annee}, utilisation de toutes les parcelles disponibles")
```

## Actions immédiates

1. **Vérifier les logs Celery** pour voir si la tâche a été exécutée et quelle année a été utilisée
2. **Vérifier l'appel depuis le frontend** pour voir quelle année est passée
3. **Lancer manuellement une analyse** pour une année qui a des parcelles (2022, 2023, ou 2024)

## Fichiers de diagnostic créés

- `diagnostic_analyses_bandes.py` : Vérifie les analyses et bandes en base
- `diagnostic_parcelles_zones.py` : Vérifie les parcelles et zones
- `verifier_chevauchement_tuiles_parcelles.py` : Vérifie le chevauchement géographique


