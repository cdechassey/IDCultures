from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0002_alter_analyseculture_unique_together_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='TuileSentinel',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('date_debut', models.DateField()),
                ('date_fin', models.DateField()),
                ('fichier', models.FileField(blank=True, null=True, upload_to='tuiles_sentinel/')),
                ('url_tuile', models.URLField(blank=True, help_text='URL de la tuile sur Sentinel Hub', max_length=500)),
                ('metadata', models.JSONField(blank=True, default=dict, help_text='Métadonnées de la tuile (résolution, bands, etc.)')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('analyse', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tuiles', to='api.analyseculture')),
            ],
            options={
                'db_table': 'tuiles_sentinel',
                'ordering': ['-date_debut'],
                'unique_together': {('analyse', 'date_debut', 'date_fin')},
            },
        ),
    ]
