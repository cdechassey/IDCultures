from django.db import migrations, models
import api.models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0005_bandesentinel_delete_tuilesentinel'),
    ]

    operations = [
        migrations.CreateModel(
            name='ApplicationSettings',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('reference_year', models.PositiveIntegerField(default=api.models.current_year, help_text='Année de référence utilisée pour calculer les périodes par défaut')),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'Paramètres applicatifs',
                'verbose_name_plural': 'Paramètres applicatifs',
            },
        ),
    ]

