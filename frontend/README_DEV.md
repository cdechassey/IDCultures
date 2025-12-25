# Développement Frontend avec Docker

## Configuration

Le frontend est configuré pour fonctionner en mode développement avec Hot Module Replacement (HMR) dans Docker.

## Démarrage

```bash
# Reconstruire l'image (si nécessaire)
docker compose build frontend

# Démarrer le conteneur
docker compose up frontend
```

Le serveur de développement sera accessible sur `http://localhost:3000`

## Fonctionnalités

- ✅ **Hot Module Replacement (HMR)** : Les modifications du code sont reflétées automatiquement dans le navigateur
- ✅ **Watch mode** : Les fichiers sont surveillés et rechargés automatiquement
- ✅ **Proxy API** : Les requêtes `/api` et `/media` sont automatiquement proxyfiées vers le backend Django
- ✅ **Volumes montés** : Les modifications locales sont immédiatement visibles dans le conteneur

## Structure

- `Dockerfile.dev` : Dockerfile pour le mode développement
- `Dockerfile` : Dockerfile pour la production (avec Nginx)
- `vite.config.js` : Configuration Vite avec support Docker

## Variables d'environnement

Assurez-vous d'avoir `VITE_MAPBOX_TOKEN` dans votre fichier `.env` à la racine du projet.

## Dépannage

### Le HMR ne fonctionne pas

1. Vérifiez que le port 3000 n'est pas utilisé par un autre processus
2. Vérifiez les logs : `docker compose logs frontend`
3. Assurez-vous que `DOCKER_ENV=true` est défini dans docker-compose.yml

### Les modifications ne sont pas détectées

Sur Windows ou WSL, le polling est activé automatiquement. Si ça ne fonctionne toujours pas, redémarrez le conteneur.

### Erreur de connexion au backend

Vérifiez que le service `web` (Django) est démarré :
```bash
docker compose ps web
```


