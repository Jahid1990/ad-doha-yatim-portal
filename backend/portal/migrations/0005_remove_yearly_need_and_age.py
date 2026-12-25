"""Separate from 0004, because PostgreSQL may refuse to alter a table whose rows were changed in the same step."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('portal', '0004_monthly_need_and_birth_date')]

    operations = [
        migrations.AlterField(model_name='yatim', name='dob', field=models.DateField()),
        migrations.AlterField(model_name='yatim', name='monthly', field=models.PositiveIntegerField()),
        migrations.RemoveField(model_name='yatim', name='age'),
        migrations.RemoveField(model_name='yatim', name='need'),
    ]
