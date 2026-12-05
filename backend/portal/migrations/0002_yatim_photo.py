from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('portal', '0001_initial')]

    operations = [
        migrations.AddField(model_name='yatim', name='photo', field=models.BinaryField(blank=True, default=b'')),
        migrations.AddField(model_name='yatim', name='photo_id', field=models.CharField(blank=True, max_length=16)),
    ]
