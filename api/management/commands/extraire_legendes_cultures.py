"""
Commande Django pour extraire toutes les légendes de culture de la base de données RPG
et créer un fichier de référence avec les codes et leurs descriptions.
"""
from django.core.management.base import BaseCommand
from api.models import TelepacParcelle
from collections import defaultdict
import json
import os


class Command(BaseCommand):
    help = 'Extrait toutes les légendes de culture de la base de données RPG'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS('Extraction des légendes de culture...'))
        
        # Récupérer toutes les combinaisons uniques de code_culture et libelle_culture
        cultures = TelepacParcelle.objects.values('code_culture', 'libelle_culture').distinct().order_by('code_culture')
        
        # Grouper par code_culture (car un même code peut avoir plusieurs libellés)
        cultures_dict = defaultdict(list)
        
        for culture in cultures:
            code = culture['code_culture']
            libelle = culture['libelle_culture']
            if code and libelle:
                # Éviter les doublons
                if libelle not in cultures_dict[code]:
                    cultures_dict[code].append(libelle)
        
        # Créer la structure de données
        result = {
            "description": "Légendes des codes de culture extraites de la base de données RPG",
            "source": "Base de données locale TelepacParcelle",
            "date_creation": "2025-12-15",
            "total_codes": len(cultures_dict),
            "cultures": {}
        }
        
        # Construire le dictionnaire des cultures
        for code, libelles in sorted(cultures_dict.items()):
            # Prendre le libellé le plus fréquent ou le premier
            libelle_principal = libelles[0] if libelles else code
            
            result["cultures"][code] = {
                "code": code,
                "libelle": libelle_principal,
                "libelles_alternatifs": libelles[1:] if len(libelles) > 1 else [],
                "description": f"{libelle_principal} - Code culture RPG: {code}"
            }
        
        # Sauvegarder dans un fichier JSON
        output_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'data')
        os.makedirs(output_dir, exist_ok=True)
        output_file = os.path.join(output_dir, 'legendes_cultures_rpg_extrait.json')
        
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        
        self.stdout.write(self.style.SUCCESS(f'\n✅ Extraction terminée !'))
        self.stdout.write(self.style.SUCCESS(f'📊 Total de codes de culture trouvés: {len(cultures_dict)}'))
        self.stdout.write(self.style.SUCCESS(f'📁 Fichier créé: {output_file}'))
        
        # Afficher un résumé
        self.stdout.write(self.style.SUCCESS('\n📋 Résumé des codes de culture:'))
        for code, libelles in sorted(cultures_dict.items())[:20]:  # Afficher les 20 premiers
            self.stdout.write(f'  {code}: {libelles[0]}')
        if len(cultures_dict) > 20:
            self.stdout.write(f'  ... et {len(cultures_dict) - 20} autres codes')



