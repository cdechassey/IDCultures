# Generated migration for adding TIFF support to BandeSentinel

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0010_rename_tuiles_zone_zone_id_annee_idx_tuiles_zone_zone_id_b18390_idx_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='bandesentinel',
            name='fichier_tiff',
            field=models.FileField(blank=True, help_text='Fichier TIFF multi-bandes contenant toutes les bandes', null=True, upload_to='bandes_sentinel/'),
        ),
        migrations.AddField(
            model_name='bandesentinel',
            name='bande_index',
            field=models.IntegerField(blank=True, help_text='Index de la bande dans le TIFF multi-bandes (0-based)', null=True),
        ),
    ]

