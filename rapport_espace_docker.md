# 📊 Rapport d'analyse de l'espace Docker

**Date:** $(date)
**Total utilisé:** ~151 GB

## Résumé par composant

| Composant | Taille totale | Récupérable | % récupérable |
|-----------|---------------|-------------|---------------|
| **Images** | 72.08 GB | 15.57 GB | 21% |
| **Volumes** | 61.88 GB | 10.52 GB | 17% |
| **Build Cache** | 15.03 GB | 15.03 GB | 100% |
| **Conteneurs** | 24.82 MB | 16.2 MB | 65% |
| **TOTAL RÉCUPÉRABLE** | | **~41 GB** | |

---

## 🖼️ Images les plus volumineuses

### Images IDCultures (projet actuel)
- `idcultures-titiler:latest` - **4.04 GB**
- `idcultures-celery:latest` - **4.04 GB**
- `idcultures-django:latest` - **4.04 GB**
- `idcultures-web:latest` - **3.72 GB**
- **Total IDCultures:** ~16 GB

### Images Xarvio
- `xarvio-back-end:latest` - **4.96 GB**
- `xarvio-celery-beat:latest` - **4.96 GB**
- `xarvio-celery2:latest` - **4.96 GB**
- `xarvio-celery:latest` - **4.96 GB**
- `xarvio-migrations:latest` - **4.96 GB**
- `mher/flower:latest` - **4.96 GB**
- **Total Xarvio:** ~30 GB

### Images Docker/Orchestrator
- `docker-orchestrator:latest` - **1.74 GB**
- `docker-embedded_cam:latest` - **1.74 GB**
- `docker-sight_server:latest` - **1.74 GB**
- `docker-api:latest` - **1.74 GB**
- **Total Docker:** ~7 GB

### Images Busitelia
- `busitelia-busitelia:latest` - **2.7 GB**
- Plusieurs images MCP: ~368 MB chacune
- **Total Busitelia:** ~4 GB

---

## 💾 Volumes les plus volumineux

- `busitelia_lmstudio_data` - **6.64 GB** (utilisé par 1 conteneur)
- Plusieurs volumes anonymes: ~526 MB chacun
- **Total volumes:** 61.88 GB

---

## 🐳 Conteneurs

- **58 conteneurs** au total
- **21 conteneurs actifs**
- **37 conteneurs arrêtés** (peuvent être supprimés)

---

## 🗑️ Actions recommandées pour libérer de l'espace

### 1. Nettoyer le cache de build (15 GB récupérables immédiatement)
```bash
docker builder prune
```

### 2. Supprimer les images non utilisées (15.57 GB récupérables)
```bash
docker image prune -a
```

### 3. Supprimer les conteneurs arrêtés (16.2 MB)
```bash
docker container prune
```

### 4. Supprimer les volumes non utilisés (10.52 GB récupérables)
```bash
docker volume prune
```

### 5. Nettoyage complet (tout ce qui n'est pas utilisé)
```bash
docker system prune -a --volumes
```

⚠️ **Attention:** Cette dernière commande supprimera TOUT ce qui n'est pas actuellement utilisé (images, conteneurs, volumes, cache).

---

## 💡 Recommandations spécifiques

1. **Images Xarvio (~30 GB):** Si vous n'utilisez plus ce projet, vous pouvez supprimer ces images
2. **Volume busitelia_lmstudio_data (6.64 GB):** Vérifiez si vous avez encore besoin de ces données
3. **Build Cache (15 GB):** Peut être supprimé en toute sécurité, il sera régénéré lors des prochains builds
4. **Conteneurs arrêtés:** 37 conteneurs arrêtés peuvent être supprimés

---

## 📝 Commandes utiles

Pour voir l'espace utilisé en temps réel:
```bash
docker system df
```

Pour voir les détails:
```bash
docker system df -v
```

Pour analyser à nouveau:
```bash
./analyse_docker_espace.sh
```



