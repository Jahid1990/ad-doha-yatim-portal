"""Replace the yearly need with a monthly one, and the age with a date of birth."""
from datetime import date

from django.db import migrations, models
from django.utils import timezone

# the made-up children of the sample
SAMPLE = {
    'AD-001': date(2015, 6, 14),
    'AD-002': date(2012, 3, 22),
    'AD-003': date(2017, 8, 9),
    'AD-004': date(2010, 5, 17),
    'AD-005': date(2013, 4, 2),
    'AD-006': date(2018, 2, 11),
    'AD-007': date(2013, 9, 27),
    'AD-008': date(2014, 7, 30),
}


def fill(apps, schema_editor):
    now = timezone.localdate()
    Yatim = apps.get_model('portal', 'Yatim')
    for y in Yatim.objects.defer('photo'):
        dob = SAMPLE.get(y.code)
        if not dob or now.year - dob.year - ((now.month, now.day) < (dob.month, dob.day)) != y.age:
            # only the age was recorded: 1 January gives that age now; an admin should enter the real date
            dob = date(now.year - y.age, 1, 1)
        Yatim.objects.filter(pk=y.pk).update(dob=dob, monthly=max(1, round(y.need / 12)))


class Migration(migrations.Migration):
    dependencies = [('portal', '0003_documents_and_general_fund')]

    operations = [
        migrations.AddField(model_name='yatim', name='dob', field=models.DateField(null=True)),
        migrations.AddField(model_name='yatim', name='monthly', field=models.PositiveIntegerField(null=True)),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
