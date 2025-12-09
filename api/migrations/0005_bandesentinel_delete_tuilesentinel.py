from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0004_alter_tuilesentinel_options_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='BandeSentinel',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('date_debut', models.DateField()),
                ('date_fin', models.DateField()),
                ('nom_bande', models.CharField(help_text='Nom de la bande (B01, B02, B03, etc.)', max_length=10)),
                ('resolution', models.IntegerField(default=10, help_text='Résolution en mètres')),
                ('fichier', models.FileField(blank=True, null=True, upload_to='bandes_sentinel/')),
                ('metadata', models.JSONField(blank=True, default=dict, help_text='Métadonnées de la bande (bbox, dimensions, etc.)')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('analyse', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='bandes', to='api.analyseculture')),
            ],
            options={
                'db_table': 'bandes_sentinel',
                'ordering': ['-date_debut', 'nom_bande'],
                'unique_together': {('analyse', 'date_debut', 'date_fin', 'nom_bande', 'resolution')},
            },
        ),
        migrations.DeleteModel(
            name='TuileSentinel',
        ),
    ]
