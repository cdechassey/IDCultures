"""
Commande Django pour importer les données officielles du fichier CULTURES.MD
et générer un fichier JSON complet avec toutes les légendes des cultures RPG.
"""
from django.core.management.base import BaseCommand
import json
import os


class Command(BaseCommand):
    help = 'Importe les données officielles du fichier CULTURES.MD et génère un JSON complet'

    def add_arguments(self, parser):
        parser.add_argument(
            '--input',
            type=str,
            default='CULTURES.MD',
            help='Chemin vers le fichier CULTURES.MD'
        )
        parser.add_argument(
            '--output',
            type=str,
            default='api/data/legendes_cultures_rpg.json',
            help='Chemin vers le fichier JSON de sortie'
        )

    def handle(self, *args, **options):
        input_file = options['input']
        output_file = options['output']
        
        self.stdout.write(self.style.SUCCESS(f'Lecture du fichier {input_file}...'))
        
        # Lire le fichier CULTURES.MD
        cultures_data = {}
        
        try:
            with open(input_file, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                
                # Parser la première ligne (en-têtes)
                if len(lines) < 2:
                    self.stdout.write(self.style.ERROR('Fichier vide ou format invalide'))
                    return
                
                headers = lines[0].strip().split('\t')
                self.stdout.write(f'En-têtes trouvés: {headers}')
                
                # Parser chaque ligne de données
                for line_num, line in enumerate(lines[1:], start=2):
                    line = line.strip()
                    if not line:
                        continue
                    
                    parts = line.split('\t')
                    if len(parts) < 6:
                        self.stdout.write(self.style.WARNING(f'Ligne {line_num} ignorée (colonnes insuffisantes): {line[:50]}...'))
                        continue
                    
                    code = parts[0].strip()
                    nom = parts[1].strip()
                    num_chapitre = parts[2].strip()
                    nom_chapitre = parts[3].strip()
                    categorie_surf = parts[4].strip()
                    categorie_ecoregime = parts[5].strip()
                    
                    # Créer l'entrée pour cette culture
                    cultures_data[code] = {
                        "code": code,
                        "libelle": nom,
                        "nom_culture": nom,
                        "num_chapitre": num_chapitre,
                        "nom_chapitre": nom_chapitre,
                        "categorie_surf_agricole": categorie_surf,
                        "categorie_ecoregime": categorie_ecoregime,
                        "description": f"{nom} - {nom_chapitre}"
                    }
                    
                    # Ajouter des informations supplémentaires selon la catégorie
                    if "CÉRÉALES" in nom_chapitre:
                        cultures_data[code]["categorie"] = "Céréale"
                    elif "OLÉAGINEUX" in nom_chapitre:
                        cultures_data[code]["categorie"] = "Oléagineux"
                    elif "LÉGUMINEUSES" in nom_chapitre:
                        cultures_data[code]["categorie"] = "Légumineuse"
                    elif "PRAIRIES" in nom_chapitre or "PÂTURAGES" in nom_chapitre:
                        cultures_data[code]["categorie"] = "Prairie"
                    elif "LÉGUMES" in nom_chapitre or "FRUITS" in nom_chapitre:
                        cultures_data[code]["categorie"] = "Légume/Fruit"
                    elif "ARBORICULTURE" in nom_chapitre or "VITICULTURE" in nom_chapitre:
                        cultures_data[code]["categorie"] = "Arboriculture"
                    elif "PLANTES À PARFUM" in nom_chapitre or "AROMATIQUES" in nom_chapitre:
                        cultures_data[code]["categorie"] = "Plante aromatique"
                    elif "INDUSTRIELLES" in nom_chapitre:
                        cultures_data[code]["categorie"] = "Culture industrielle"
                    else:
                        cultures_data[code]["categorie"] = "Autre"
            
            # Créer la structure JSON complète
            result = {
                "description": "Légendes officielles complètes des codes de culture du Registre Parcellaire Graphique (RPG) français",
                "source": "Fichier CULTURES.MD - Nomenclature officielle du RPG",
                "date_creation": "2025-12-15",
                "date_mise_a_jour": "2025-12-15",
                "note": "Ces codes sont utilisés dans le système Telepac pour identifier les cultures déclarées par les agriculteurs",
                "total_codes": len(cultures_data),
                "cultures": cultures_data
            }
            
            # Créer le répertoire de sortie si nécessaire
            output_dir = os.path.dirname(output_file)
            if output_dir and not os.path.exists(output_dir):
                os.makedirs(output_dir, exist_ok=True)
            
            # Sauvegarder le fichier JSON
            with open(output_file, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            
            self.stdout.write(self.style.SUCCESS(f'\n✅ Import terminé avec succès !'))
            self.stdout.write(self.style.SUCCESS(f'📊 Total de codes de culture importés: {len(cultures_data)}'))
            self.stdout.write(self.style.SUCCESS(f'📁 Fichier créé: {output_file}'))
            
            # Afficher quelques exemples
            self.stdout.write(self.style.SUCCESS('\n📋 Exemples de cultures importées:'))
            for i, (code, data) in enumerate(sorted(cultures_data.items())[:10]):
                self.stdout.write(f'  {code}: {data["libelle"]} ({data["nom_chapitre"]})')
            if len(cultures_data) > 10:
                self.stdout.write(f'  ... et {len(cultures_data) - 10} autres codes')
                
        except FileNotFoundError:
            self.stdout.write(self.style.ERROR(f'Fichier {input_file} non trouvé'))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Erreur lors de l\'import: {str(e)}'))
            import traceback
            traceback.print_exc()



