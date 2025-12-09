from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model


class Command(BaseCommand):
    help = 'Crée un superuser avec email et mot de passe'

    def add_arguments(self, parser):
        parser.add_argument('email', type=str, help='Email du superuser')
        parser.add_argument('password', type=str, help='Mot de passe du superuser')

    def handle(self, *args, **options):
        User = get_user_model()
        email = options['email']
        password = options['password']
        username = email.split('@')[0]

        # Vérifie si l'utilisateur existe déjà
        existing_user = User.objects.filter(email=email).first()
        if existing_user:
            existing_user.set_password(password)
            existing_user.is_superuser = True
            existing_user.is_staff = True
            existing_user.save()
            self.stdout.write(
                self.style.SUCCESS(f'Superuser mis à jour: {email}')
            )
        else:
            User.objects.create_superuser(
                username=username,
                email=email,
                password=password
            )
            self.stdout.write(
                self.style.SUCCESS(f'Superuser créé: {email}')
            )


