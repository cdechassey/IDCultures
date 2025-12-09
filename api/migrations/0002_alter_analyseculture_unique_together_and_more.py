from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0001_initial'),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name='analyseculture',
            unique_together=set(),
        ),
        migrations.AddField(
            model_name='analyseculture',
            name='parcelle',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='analyses', to='api.telepacparcelle'),
        ),
        migrations.AlterField(
            model_name='analyseculture',
            name='zone',
            field=models.ForeignKey(blank=True, help_text='Zone qui a permis de trouver cette parcelle', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='analyses_parcelles', to='api.zoneanalyse'),
        ),
        migrations.AlterUniqueTogether(
            name='analyseculture',
            unique_together={('parcelle', 'annee')},
        ),
    ]
