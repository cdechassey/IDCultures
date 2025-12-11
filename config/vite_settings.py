"""
Configuration Vite pour le développement avec HMR
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Configuration Vite
VITE_DEV_MODE = os.environ.get('VITE_DEV_MODE', 'False').lower() == 'true'
VITE_DEV_SERVER_HOST = os.environ.get('VITE_DEV_SERVER_HOST', 'localhost')
VITE_DEV_SERVER_PORT = int(os.environ.get('VITE_DEV_SERVER_PORT', '5173'))

# Template tag pour charger les assets Vite
def vite_asset_url(asset_path):
    """
    Retourne l'URL de l'asset selon le mode (dev ou prod)
    """
    if VITE_DEV_MODE:
        return f"http://{VITE_DEV_SERVER_HOST}:{VITE_DEV_SERVER_PORT}/{asset_path}"
    else:
        # En production, utiliser les fichiers compilés
        manifest_path = BASE_DIR / 'static' / 'dist' / '.vite' / 'manifest.json'
        if manifest_path.exists():
            import json
            with open(manifest_path) as f:
                manifest = json.load(f)
                if asset_path in manifest:
                    return f"/static/dist/{manifest[asset_path]['file']}"
        return f"/static/{asset_path}"
