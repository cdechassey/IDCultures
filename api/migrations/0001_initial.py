import django.contrib.gis.db.models.fields
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        migrations.CreateModel(
            name='ZoneAnalyse',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('nom', models.CharField(blank=True, max_length=200)),
                ('geometry', django.contrib.gis.db.models.fields.PolygonField(srid=4326)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'zones_analyse',
                'ordering': ['-created_at'],
            },
        ),
        migrations.CreateModel(
            name='TelepacParcelle',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code_parcelle', models.CharField(max_length=50, unique=True)),
                ('annee', models.IntegerField()),
                ('code_culture', models.CharField(max_length=10)),
                ('libelle_culture', models.CharField(max_length=200)),
                ('surface', models.FloatField()),
                ('geometry', django.contrib.gis.db.models.fields.PolygonField(srid=4326)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'telepac_parcelles',
                'indexes': [models.Index(fields=['annee'], name='telepac_par_annee_8ab48b_idx'), models.Index(fields=['code_culture'], name='telepac_par_code_cu_42b826_idx')],
            },
        ),
        migrations.CreateModel(
            name='AnalyseCulture',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('annee', models.IntegerField()),
                ('code_culture', models.CharField(blank=True, max_length=10, null=True)),
                ('libelle_culture', models.CharField(blank=True, max_length=200, null=True)),
                ('confiance', models.FloatField(blank=True, null=True)),
                ('donnees_sentinel', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('zone', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='analyses', to='api.zoneanalyse')),
            ],
            options={
                'db_table': 'analyses_culture',
                'ordering': ['-annee'],
                'unique_together': {('zone', 'annee')},
            },
        ),
    ]
