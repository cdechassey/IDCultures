from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0003_tuilesentinel'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='tuilesentinel',
            options={'ordering': ['-date_debut', 'type_tuile']},
        ),
        migrations.AlterUniqueTogether(
            name='tuilesentinel',
            unique_together=set(),
        ),
        migrations.AddField(
            model_name='tuilesentinel',
            name='resolution',
            field=models.IntegerField(default=10, help_text='Résolution en mètres'),
        ),
        migrations.AddField(
            model_name='tuilesentinel',
            name='type_tuile',
            field=models.CharField(default='rgb', help_text='Type de tuile: rgb, ndvi, false_color, etc.', max_length=50),
        ),
        migrations.AddField(
            model_name='tuilesentinel',
            name='zone',
            field=models.ForeignKey(blank=True, help_text="Zone directe si pas d'analyse associée", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tuiles', to='api.zoneanalyse'),
        ),
        migrations.AlterField(
            model_name='tuilesentinel',
            name='analyse',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tuiles', to='api.analyseculture'),
        ),
        migrations.AlterField(
            model_name='tuilesentinel',
            name='metadata',
            field=models.JSONField(blank=True, default=dict, help_text='Métadonnées de la tuile (bbox, dimensions, bands, etc.)'),
        ),
        migrations.AlterUniqueTogether(
            name='tuilesentinel',
            unique_together={('analyse', 'zone', 'date_debut', 'date_fin', 'type_tuile', 'resolution')},
        ),
    ]
