import django.db.models.deletion
from django.db import migrations, models


def mark_general(apps, schema_editor):
    # gifts still waiting without a child were given "where most needed"
    apps.get_model('portal', 'Donation').objects.filter(yatim__isnull=True).update(general=True)


class Migration(migrations.Migration):
    dependencies = [('portal', '0002_yatim_photo')]

    operations = [
        migrations.AddField(model_name='donation', name='general', field=models.BooleanField(default=False)),
        migrations.RunPython(mark_general, migrations.RunPython.noop),
        migrations.CreateModel(
            name='Document',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(max_length=20)),
                ('name', models.CharField(max_length=80)),
                ('content_type', models.CharField(max_length=20)),
                ('size', models.PositiveIntegerField()),
                ('data', models.BinaryField()),
                ('added', models.DateTimeField(auto_now_add=True)),
                ('yatim', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='portal.yatim')),
            ],
        ),
    ]
