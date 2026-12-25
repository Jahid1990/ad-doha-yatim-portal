"""Load the fictitious sample data. Does nothing if the database already has profiles."""
import json
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from portal.models import Donation, Donor, Institution, Payment, Update, Yatim

SEED = Path(__file__).resolve().parents[2] / 'seed.json'


class Command(BaseCommand):
    help = 'Load the fictitious sample data into an empty database.'

    @transaction.atomic
    def handle(self, *args, **options):
        if Yatim.objects.exists():
            self.stdout.write('Data already present; nothing loaded.')
            return
        data = json.loads(SEED.read_text(encoding='utf-8'))

        for code, (name, district, area, phone, email) in data['inst'].items():
            Institution.objects.create(code=code, name=name, district=district, area=area, phone=phone, email=email)

        yatims = {}
        for k in data['kids']:
            yatims[k['id']] = Yatim.objects.create(
                code=k['id'], name=k['name'], dob=k['dob'], sex=k['sex'], cls=k['cls'], institution_id=k['inst'],
                monthly=k['monthly'], dream=k['dream'], attendance=k['att'], results=k['res'], family=k['fam'])
            for date, text in k['up']:
                Update.objects.create(yatim=yatims[k['id']], date=date, text=text, approved=True)

        # created in receipt order, so later receipt numbers carry on from these
        for p in data['payments']:
            Payment.objects.create(receipt=p['rcpt'], date=p['date'], yatim=yatims[p['kid']],
                                   head=p['head'], amount=p['amt'])

        # sample donors get no password: an admin issues a sign-in code to try one
        donors = {}
        for d in data['donors']:
            user = User.objects.create_user(username=d['login'], password=None)
            donors[d['id']] = Donor.objects.create(code=d['id'], user=user, name=d['name'], prefs=d['prefs'])

        for d in reversed(data['donations']):
            Donation.objects.create(
                number=d['no'], date=d['date'], donor=donors.get(d['did']), donor_name=d['donor'],
                yatim=yatims.get(d['kid']), general=d.get('general', False), amount=d['amt'], fund_type=d['type'],
                method=d['via'], status=d['status'])

        for q in data['queue']:
            Update.objects.create(yatim=yatims[q['kid']], date=timezone.localdate(), text=q['text'])

        self.stdout.write(f'Loaded {len(yatims)} profiles, {len(donors)} donors and {len(data["donations"])} donations.')
