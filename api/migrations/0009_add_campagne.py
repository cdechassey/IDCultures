from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0008_add_tuile_zone'),
    ]

    operations = [
        migrations.CreateModel(
            name='Campagne',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code_culture', models.CharField(help_text='Code de la culture (ex: BTH, MIS, COLZ)', max_length=10, unique=True)),
                ('libelle_culture', models.CharField(help_text='Libellé de la culture pour référence', max_length=200)),
                ('date_semis_debut', models.DateField(help_text='Date approximative de début de semis')),
                ('date_semis_fin', models.DateField(help_text='Date approximative de fin de semis')),
                ('date_recolte_debut', models.DateField(help_text='Date approximative de début de récolte')),
                ('date_recolte_fin', models.DateField(help_text='Date approximative de fin de récolte')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'Campagne',
                'verbose_name_plural': 'Campagnes',
                'db_table': 'campagnes',
                'ordering': ['code_culture'],
            },
        ),
    ]
