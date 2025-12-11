from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0007_add_analyse_progress'),
    ]

    operations = [
        migrations.CreateModel(
            name='TuileZone',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('annee', models.IntegerField(help_text='Année de la tuile')),
                ('date_debut', models.DateField(help_text='Date de début de la période d\'acquisition')),
                ('date_fin', models.DateField(help_text='Date de fin de la période d\'acquisition')),
                ('nom_bande', models.CharField(help_text='Nom de la bande (B02, B03, B04, etc.)', max_length=10)),
                ('resolution', models.IntegerField(default=10, help_text='Résolution en mètres')),
                ('fichier', models.FileField(blank=True, null=True, upload_to='tuiles_zone/')),
                ('metadata', models.JSONField(blank=True, default=dict, help_text='Métadonnées de la tuile (bbox, dimensions, etc.)')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('zone', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tuiles', to='api.zoneanalyse')),
            ],
            options={
                'db_table': 'tuiles_zone',
                'ordering': ['-date_debut', 'nom_bande'],
            },
        ),
        migrations.AddField(
            model_name='bandesentinel',
            name='tuile_zone',
            field=models.ForeignKey(blank=True, help_text='Tuile complète depuis laquelle cette bande a été découpée', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='bandes_parcelles', to='api.tuilezone'),
        ),
        migrations.AddIndex(
            model_name='tuilezone',
            index=models.Index(fields=['zone', 'annee', 'date_debut'], name='tuiles_zone_zone_id_annee_idx'),
        ),
        migrations.AddIndex(
            model_name='tuilezone',
            index=models.Index(fields=['zone', 'nom_bande', 'resolution'], name='tuiles_zone_zone_bande_idx'),
        ),
        migrations.AlterUniqueTogether(
            name='tuilezone',
            unique_together={('zone', 'annee', 'date_debut', 'date_fin', 'nom_bande', 'resolution')},
        ),
    ]

