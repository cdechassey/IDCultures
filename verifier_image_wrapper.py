#!/usr/bin/env python3
"""
Wrapper pour exécuter verifier_image_sentinel.py dans le contexte Django
"""

import os
import sys
import django

# Configuration Django
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

# Maintenant importer et exécuter le script principal
if __name__ == '__main__':
    # Importer le module principal
    import verifier_image_sentinel
    sys.exit(verifier_image_sentinel.main())


