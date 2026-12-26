import base64
import json
from datetime import date, timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase

from . import models, security
from .models import AdminKey, Attempt, AuditLog, Document, Donation, Donor, Institution, Payment, Yatim


def segment(marker, payload):
    return bytes([0xFF, marker]) + (len(payload) + 2).to_bytes(2, 'big') + payload


# the smallest structure the photo check accepts, carrying a location tag that must be removed
JPEG = (b'\xff\xd8' + segment(0xE0, b'JFIF\0') + segment(0xE1, b'Exif\0SECRET-LOCATION')
        + segment(0xC0, b'\x08\x00\x0a\x00\x0a\x01\x01\x11\x00') + segment(0xDA, b'\x01\x01\x00\x00\x3f\x00')
        + b'\x00\xff\xd9')
IMAGE = 'data:image/jpeg;base64,' + base64.b64encode(JPEG).decode()


def born(age):
    # a birthday on 1 January, so the age is right on any day the tests run
    return f'{models.timezone.localdate().year - age}-01-01'


class PortalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed', verbosity=0, stdout=StringIO())
        User.objects.create_superuser('boss@example.org', password='Boss-pass-12345')

    def post(self, client, path, **body):
        return client.post(f'/api/{path}', json.dumps(body), content_type='application/json')

    def password_step(self):
        client = Client()
        self.assertEqual(self.post(client, 'login', login='boss@example.org', secret='Boss-pass-12345').status_code, 200)
        return client

    def phone_code(self, secret, steps=0):
        return security.code_at(secret, int(security.time.time()) // security.STEP + steps)

    def admin(self):
        AdminKey.objects.all().delete()
        client = self.password_step()
        secret = self.state(client)['adminCode']['key'].replace(' ', '')
        r = self.post(client, 'admin-code', code=self.phone_code(secret))
        self.assertEqual(r.status_code, 200, r.content)
        return client

    def trx(self):
        self.gifts = getattr(self, 'gifts', 0) + 1
        return f'TESTGIFT{self.gifts:02d}'

    def donor(self, login='new@example.org'):
        client = Client()
        r = self.post(client, 'signup', name='New Donor', login=login, password='Donor-pass-77', again='Donor-pass-77')
        self.assertEqual(r.status_code, 200, r.content)
        return client

    def state(self, client):
        return client.get('/api/state').json()

    def test_page_asks_for_the_current_script(self):
        page = Client().get('/')
        self.assertRegex(page.content.decode(), r'<script nonce="[\w-]+" src="/static/server\.js\?v=[0-9a-f]{12}"></script>')
        self.assertEqual(page['Cache-Control'], 'no-cache')

    def test_public_sees_no_private_records(self):
        s = self.state(Client())
        self.assertIsNone(s['user'])
        self.assertEqual((s['donors'], s['donations'], s['queue']), ([], [], []))
        self.assertEqual(len(s['kids']), 8)
        allowed = {'id', 'sex', 'band', 'level', 'monthly', 'budget', 'ended', 'funded', 'paid'}
        self.assertTrue(all(set(k) == allowed for k in s['kids']))
        self.assertEqual(s['inst'], {})
        page = Client().get('/api/state').content.decode()
        for y in Yatim.objects.select_related('institution'):
            for private in (y.name, y.institution.name, y.institution.district, y.dream, y.dob.isoformat()):
                self.assertNotIn(private, page)
        self.assertNotIn('RC-', page)  # no single payments

    def test_public_age_range_and_school_level(self):
        for age, band in ((4, '4–6'), (6, '4–6'), (7, '7–9'), (12, '10–12'), (18, '16–18'), (19, '18+')):
            self.assertEqual(Yatim(dob=date.fromisoformat(born(age))).age_band, band)
        for cls, level in (('Class 5', 'Primary'), ('class 6', 'Secondary'), ('৩', 'Primary'), ('10th', 'Secondary'),
                           ('HSC 2nd year', ''), ('Hifz', '')):
            self.assertEqual(Yatim(cls=cls).level, level, cls)

    def test_donor_knows_only_the_children_they_support(self):
        client, admin = self.donor(), self.admin()
        number = self.post(client, 'donate', kid='AD-006', type='Zakat', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        self.assertFalse(any('name' in k for k in self.state(client)['kids']))  # not before it is verified
        self.post(admin, 'admin/verify', no=number, amount=500)
        s = self.state(client)
        self.assertEqual([k['id'] for k in s['kids'] if 'name' in k], ['AD-006'])
        self.assertFalse(any('fam' in k or 'dob' in k for k in s['kids']))
        child = Yatim.objects.get(code='AD-006')
        self.assertEqual(s['inst'], {child.institution_id: [child.institution.name, '', '', '', '']})

    def test_seeded_totals_match_the_sample(self):
        kids = self.state(Client())['kids']
        self.assertEqual(sum(k['funded'] for k in kids), 159000)
        self.assertEqual(sum(k['paid'] for k in kids), 146500)
        spent = self.state(Client())['spent']
        self.assertEqual(sum(sum(month) for month in spent.values()), 146500)

    def test_admin_sees_everything(self):
        s = self.state(self.admin())
        self.assertEqual(s['user'], {'role': 'admin'})
        self.assertTrue(all('fam' in k for k in s['kids']))
        self.assertEqual((len(s['donors']), len(s['queue'])), (7, 2))

    def test_donor_sees_only_own_records(self):
        client = self.donor()
        s = self.state(client)
        self.assertEqual([d['login'] for d in s['donors']], ['new@example.org'])
        self.assertEqual(s['donations'], [])
        self.assertFalse(any('fam' in k for k in s['kids']))

    def test_only_admins_can_use_admin_actions(self):
        for client in (Client(), self.donor()):
            for path in ('donation', 'cancel', 'verify', 'reject', 'approve', 'discard', 'pay', 'yatim', 'yatim-edit', 'donor', 'donor-edit', 'newcode',
                         'photo', 'document', 'document-remove'):
                self.assertEqual(self.post(client, f'admin/{path}').status_code, 403, path)

    def test_csrf_is_required(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.post(client, 'donate', type='Zakat', via='bKash').status_code, 403)

    def test_donation_counts_only_after_verification(self):
        before = self.state(Client())['kids'][5]['funded']
        number = self.post(self.donor(), 'donate', kid='AD-006', type='Zakat', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        self.assertEqual(self.state(Client())['kids'][5]['funded'], before)
        admin = self.admin()
        self.assertEqual(self.post(admin, 'admin/verify', no=number).status_code, 400)  # no amount
        self.assertEqual(self.post(admin, 'admin/verify', no=number, amount=999999).status_code, 400)
        self.assertEqual(self.post(admin, 'admin/verify', no=number, amount=500).status_code, 200)
        self.assertEqual(self.state(Client())['kids'][5]['funded'], before + 500)
        self.assertEqual(self.post(admin, 'admin/verify', no=number, amount=500).status_code, 400)  # only once

    def test_payment_cannot_exceed_balance(self):
        admin = self.admin()
        k = self.state(admin)['kids'][0]
        balance = k['funded'] - sum(p[2] for p in k['pay'])
        self.assertEqual(self.post(admin, 'admin/pay', kid=k['id'], head=0, amount=balance + 1, date='2026-01-05').status_code, 400)
        count = Payment.objects.count()
        self.assertEqual(self.post(admin, 'admin/pay', kid=k['id'], head=0, amount=balance, date='2026-01-05').status_code, 200)
        self.assertEqual(Payment.objects.count(), count + 1)
        self.assertEqual(len(set(Payment.objects.values_list('receipt', flat=True))), count + 1)

    def test_signin_code_must_be_replaced_by_a_password(self):
        made = self.post(self.admin(), 'admin/donor', name='Code Donor', login='01711-000000').json()
        self.assertNotEqual(Donor.objects.get(code=made['id']).signin_code, made['code'])  # stored hashed
        client = Client()
        self.assertEqual(self.post(client, 'login', login='01711000000', secret=made['code']).status_code, 200)
        s = self.state(client)
        self.assertIsNone(s['user'])
        self.assertEqual(s['mustChange'], made['id'])
        self.assertEqual(s['donations'], [])
        r = self.post(client, 'set-password', password='Fresh-pass-42', again='Fresh-pass-42')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.state(client)['user'], {'role': 'donor', 'id': made['id']})
        self.assertEqual(self.post(Client(), 'login', login='01711000000', secret=made['code']).status_code, 400)

    def test_repeated_wrong_passwords_are_blocked(self):
        client = Client()
        for _ in range(6):
            self.assertEqual(self.post(client, 'login', login='boss@example.org', secret='nope').status_code, 400)
        r = self.post(client, 'login', login='boss@example.org', secret='Boss-pass-12345')
        self.assertEqual(r.status_code, 429)

    def test_refused_signups_still_count_towards_the_limit(self):
        client = Client()
        codes = [self.post(client, 'signup', name='x').status_code for _ in range(6)]
        self.assertEqual(codes, [400] * 5 + [429])

    def test_eligibility_rule(self):
        family = {k: 'x' for k in ('father', 'fjob', 'fdeath', 'addr', 'mother', 'mjob', 'loc', 'district')}
        family['sib'] = '1'
        base = dict(name='Test T.', cls='Class 4', inst='Noor Hifz Madrasa', monthly=500, consent=True, family=family)
        admin = self.admin()
        add = lambda **kw: self.post(admin, 'admin/yatim', **{**base, **kw}).status_code
        self.assertEqual(add(sex='boy', dob=born(12), eligible=True), 400)
        self.assertEqual(add(sex='girl', dob=born(18), eligible=True), 400)
        self.assertEqual(add(sex='boy', dob=born(3), eligible=True), 400)
        self.assertEqual(add(sex='boy', dob='not a date', eligible=True), 400)
        self.assertEqual(add(sex='boy', dob=born(11), eligible=False), 400)
        self.assertEqual(add(sex='boy', dob=born(11), eligible=True), 200)
        self.assertEqual(add(sex='girl', dob=born(17), eligible=True), 200)
        self.assertEqual(Yatim.objects.count(), 10)

    def test_the_institution_is_typed_in(self):
        admin = self.admin()
        old = self.state(admin)['kids'][0]
        base = dict(kid='AD-001', name='A', cls='C', sex='boy', dob=born(9), monthly=500, family=old['fam'])
        edit = lambda inst, district='', **kw: self.post(
            admin, 'admin/yatim-edit', **{**base, 'inst': inst, 'instDistrict': district, **kw}).status_code
        name = "<b>Hill & Girls' School"
        self.assertEqual(edit(''), 400)
        self.assertEqual(edit(name), 400)  # not on record, so the district is needed
        self.assertEqual(edit(name, 'Bandarban', name=''), 400)
        self.assertEqual(Institution.objects.count(), 4)  # refused, so nothing is left behind
        self.assertEqual(edit(name, 'Bandarban'), 200)
        s = self.state(admin)
        self.assertEqual(s['inst'][s['kids'][0]['inst']], ['bHill and Girls’ School', 'Bandarban', '', '', ''])
        self.assertEqual(edit(name.upper(), 'bandarban'), 200)
        self.assertEqual(Institution.objects.count(), 5)
        for typed in (('padma school & college',), ("Shapla Girls' School", 'Mymensingh')):  # known ones are reused
            self.assertEqual(edit(*typed), 200)
        self.assertEqual(Yatim.objects.get(code='AD-001').institution_id, 'shapla')
        self.assertEqual(Institution.objects.count(), 5)
        self.assertEqual(edit('Padma School & College', 'Dhaka'), 200)  # same name elsewhere is another one
        self.assertEqual(edit('Padma School & College'), 400)  # now the name alone is not enough
        self.assertEqual(Institution.objects.count(), 6)

    def test_gift_needs_an_amount_and_an_unused_transaction_id(self):
        donor, admin = self.donor(), self.admin()
        give = lambda **kw: self.post(donor, 'donate', **{'kid': 'AD-006', 'type': 'Sadaqah', 'via': 'bKash', **kw})
        for bad in ({}, dict(claimed=500), dict(trx='9AB1CD2EF3'), dict(claimed=0, trx='9AB1CD2EF3'),
                    dict(claimed=500, trx='<b>123456'), dict(claimed=500, trx='short')):
            self.assertEqual(give(**bad).status_code, 400, bad)
        number = give(claimed=500, trx=' 9ab1cd2ef3 ').json()['no']
        self.assertEqual(give(claimed=500, trx='9AB1CD2EF3').status_code, 400)  # used once already
        self.assertEqual(give(claimed=500, trx='9AB1CD2EF3', via='Nagad').status_code, 200)  # each method has its own IDs
        Attempt.objects.all().delete()  # the hourly limit is tested elsewhere
        for via in ('Nagad', 'Bangla QR', 'Bank transfer'):
            self.assertEqual(give(via=via).status_code, 400, via)
        self.assertEqual(give(claimed=500, trx='FT-2026/00012345', via='Bank transfer').status_code, 200)
        self.assertEqual(give(claimed=500, trx='FT-2026/00012345', via='bKash').status_code, 400)
        row = next(d for d in self.state(admin)['donations'] if d['no'] == number)
        self.assertEqual((row['trx'], row['claimed'], row['amt'], row['status']), ('9AB1CD2EF3', 500, None, 'Pending'))
        self.assertEqual(self.post(admin, 'admin/verify', no=number).status_code, 400)  # the admin enters the amount
        self.assertEqual(self.post(admin, 'admin/reject', no=number).status_code, 200)
        again = give(claimed=500, trx='9AB1CD2EF3').json()['no']  # a rejected gift frees its ID
        self.assertEqual(self.post(admin, 'admin/verify', no=again, amount=450).status_code, 200)
        self.assertEqual(Donation.objects.get(number=again).amount, 450)

    def test_site_works_before_any_child_is_added(self):
        for model in (Payment, Donation, Yatim):
            model.objects.all().delete()
        self.assertEqual(self.state(Client())['kids'], [])
        number = self.post(self.donor(), 'donate', type='Zakat', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        r = self.post(self.admin(), 'admin/verify', no=number, amount=500)
        self.assertEqual(r.status_code, 400)
        self.assertIn('Add a yatim', r.json()['error'])

    def test_admin_can_record_a_gift_that_has_arrived(self):
        admin, donor = self.admin(), self.donor()
        code = self.state(donor)['user']['id']
        base = dict(donor=code, kid='AD-006', amount=700, date='2024-03-05', type='Zakat', via='Cash', trx='')
        record = lambda **kw: self.post(admin, 'admin/donation', **{**base, **kw})
        tomorrow = (models.timezone.localdate() + timedelta(days=1)).isoformat()
        for bad in (dict(donor=''), dict(donor='D-999'), dict(kid='AD-999'), dict(amount=0), dict(amount='x'),
                    dict(amount=99_999_999), dict(date=tomorrow), dict(date=''), dict(type='Other'), dict(via='Cheque'),
                    dict(via='bKash', trx='no'), dict(kid='AD-005')):  # AD-005: support has ended
            self.assertEqual(record(**bad).status_code, 400, bad)
        self.assertEqual(self.state(donor)['donations'], [])
        self.assertEqual(record().status_code, 200)
        mine = self.state(donor)['donations']
        self.assertEqual([(d['amt'], d['date'], d['via'], d['status'], d['kid'], d['general']) for d in mine],
                         [(700, '2024-03-05', 'Cash', 'Verified', 'AD-006', False)])
        self.assertEqual(self.state(Client())['kids'][5]['funded'], 700)
        self.assertEqual(record(donor='guest', kid='', via='Nagad', trx='71ABCD23').status_code, 200)
        self.assertTrue(Donation.objects.get(trx='71ABCD23').general)
        self.assertEqual(record(via='Nagad', trx='71abcd23').status_code, 400)  # already used
        self.assertEqual(len(self.state(donor)['donations']), 1)  # the guest gift is not theirs
        self.assertEqual(self.post(donor, 'donate', type='Zakat', via='Cash', claimed=5, trx='CASH-1').status_code, 400)

    def test_payment_date(self):
        admin = self.admin()
        pay = lambda day: self.post(admin, 'admin/pay', kid='AD-001', head=0, amount=10, date=day)
        tomorrow = (models.timezone.localdate() + timedelta(days=1)).isoformat()
        for bad in ('', 'x', '1999-12-31', tomorrow):
            self.assertEqual(pay(bad).status_code, 400, bad)
        self.assertEqual(pay('2024-05-09').status_code, 200)
        row = Payment.objects.order_by('pk').last()
        self.assertEqual((row.date, row.receipt[:5]), (date(2024, 5, 9), 'RC-24'))

    def test_mistakes_are_cancelled_not_deleted(self):
        admin, donor = self.admin(), self.donor()
        me = self.state(donor)['user']['id']
        gift = dict(donor=me, kid='AD-006', amount=700, date='2024-03-05', type='Zakat', via='Nagad', trx='71ABCD23')
        self.assertEqual(self.post(admin, 'admin/donation', **gift).status_code, 200)
        number = Donation.objects.get(trx='71ABCD23').number
        self.assertEqual(self.state(Client())['received']['2024-03'], 700)
        self.post(admin, 'admin/pay', kid='AD-006', head=1, amount=600, date='2024-04-01')
        receipt = Payment.objects.order_by('pk').last().receipt
        cancel = lambda no, reason='typed twice': self.post(admin, 'admin/cancel', no=no, reason=reason)
        r = cancel(number)
        self.assertEqual(r.status_code, 400)
        self.assertIn('already been paid out', r.json()['error'])
        for bad in ((receipt, ''), (receipt, '<>'), ('RC-000', 'typed twice'), ('DN-0142', 'only waiting')):
            self.assertEqual(cancel(*bad).status_code, 400, bad)
        self.assertEqual(cancel(receipt).status_code, 200)
        self.assertEqual(cancel(receipt).status_code, 400)  # only once
        self.assertEqual(self.state(donor)['kids'][5]['pay'], [['2024-04-01', 1, 600, receipt, True]])  # still listed, no reason
        self.assertEqual(cancel(number).status_code, 200)
        public = self.state(Client())
        self.assertEqual((public['kids'][5]['funded'], public['received'].get('2024-03')), (0, None))
        self.assertEqual(public['kids'][5]['paid'], 0)
        self.assertNotIn('2024-04', public['spent'])
        mine = self.state(donor)['donations'][0]
        self.assertEqual((mine['status'], 'reason' in mine), ('Cancelled', False))
        self.assertEqual(self.state(admin)['donations'][-1]['reason'], 'typed twice')
        self.assertEqual(AuditLog.objects.filter(action='cancel').count(), 2)
        self.assertEqual(self.post(admin, 'admin/donation', **gift).status_code, 200)  # its transaction ID is free again

    def test_admin_can_edit_a_donor(self):
        admin, donor = self.admin(), self.donor()
        number = self.post(donor, 'donate', type='Zakat', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        code = self.state(donor)['user']['id']
        edit = lambda **kw: self.post(admin, 'admin/donor-edit', **{
            'id': code, 'name': 'New Donor', 'login': 'new@example.org', **kw})
        for bad in (dict(id='D-999'), dict(name='<'), dict(login='12345'), dict(login='ahmed@example.com'),
                    dict(login='boss@example.org')):
            self.assertEqual(edit(**bad).status_code, 400, bad)
        self.assertEqual(edit().status_code, 200)
        self.assertFalse(AuditLog.objects.filter(action='edit-donor').exists())  # nothing changed, nothing logged
        self.assertEqual(edit(name='<b>Renamed</b>', login='+880 1711-000000').status_code, 200)
        s = self.state(donor)  # still signed in
        self.assertEqual((s['donors'][0]['name'], s['donors'][0]['login']), ('bRenamed/b', '01711000000'))
        self.assertEqual(Donation.objects.get(number=number).donor_name, 'bRenamed/b')
        self.assertNotIn('01711000000', AuditLog.objects.get(action='edit-donor').detail)
        for login, status in (('new@example.org', 400), ('01711000000', 200), ('+8801711-000000', 200)):
            self.assertEqual(self.post(Client(), 'login', login=login, secret='Donor-pass-77').status_code, status, login)

    def test_bkash_number_comes_from_the_settings(self):
        with self.settings(BKASH_NUMBER='01700000000'):
            self.assertEqual(self.state(Client())['bkash'], '01700000000')

    def test_months_ahead_until_12_for_boys_and_18_for_girls(self):
        for sex, dob, now, months in (
                ('boy', date(2015, 6, 14), date(2026, 12, 3), 6), ('girl', date(2015, 6, 14), date(2026, 12, 3), 78),
                ('boy', date(2015, 6, 14), date(2027, 6, 13), 1), ('boy', date(2015, 6, 14), date(2027, 6, 14), 0),
                ('girl', date(2008, 2, 29), date(2026, 2, 28), 1), ('girl', date(2008, 2, 29), date(2026, 3, 1), 0)):
            with patch.object(models.timezone, 'localdate', return_value=now):
                child = Yatim(sex=sex, dob=dob, monthly=2000)
                self.assertEqual((child.months, child.budget), (months, 2000 * months), (sex, dob, now))

    def test_only_money_in_hand_counts_towards_the_budget(self):
        admin, donor = self.admin(), self.donor()
        k = self.state(admin)['kids'][3]  # AD-004: most of what she received is already paid out
        in_hand = k['funded'] - sum(p[2] for p in k['pay'])
        child = Yatim.objects.get(code='AD-004')
        Yatim.objects.filter(pk=child.pk).update(dob=born(16))  # keeps the test valid in later years
        child.refresh_from_db()
        needed = child.budget - in_hand
        number = self.post(donor, 'donate', kid='AD-004', type='Sadaqah', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        self.assertEqual(self.post(admin, 'admin/verify', no=number, amount=needed + 1).status_code, 400)
        self.assertEqual(self.post(admin, 'admin/verify', no=number, amount=needed).status_code, 200)

    def test_no_new_gifts_after_support_has_ended(self):
        admin, donor = self.admin(), self.donor()
        number = self.post(donor, 'donate', kid='AD-006', type='Sadaqah', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        Yatim.objects.filter(code='AD-006').update(dob=born(18))
        self.assertEqual(self.state(admin)['kids'][5]['months'], 0)
        r = self.post(admin, 'admin/verify', no=number, amount=500)
        self.assertEqual(r.status_code, 400)
        self.assertIn('has ended', r.json()['error'])
        self.assertEqual(self.post(donor, 'donate', kid='AD-006', type='Sadaqah', via='Nagad', claimed=500, trx=self.trx()).status_code, 400)

    def test_admin_can_edit_a_child(self):
        admin = self.admin()
        old = self.state(admin)['kids'][0]  # AD-001
        base = dict(kid='AD-001', name='Changed C.', cls='Class 6', sex='boy', dob=born(12), inst='Darul Ilm Madrasa', monthly=2500,
                    dream='<b>Teach</b>', family={**old['fam'], 'sib': '0', 'addr': 'New village'})
        edit = lambda **kw: self.post(admin, 'admin/yatim-edit', **{**base, **kw})
        for bad in (dict(kid='AD-999'), dict(dob=''), dict(monthly=99), dict(name=''),
                    dict(family={}), dict(inst='nowhere')):
            self.assertEqual(edit(**bad).status_code, 400, bad)
        self.assertEqual(self.state(admin)['kids'][0], old)  # a refused edit changes nothing

        r = edit()
        self.assertEqual(r.status_code, 200, r.content)
        new = self.state(admin)['kids'][0]
        self.assertEqual((new['name'], new['cls'], new['dob'], new['inst'], new['monthly'], new['dream']),
                         ('Changed C.', 'Class 6', born(12), 'ilm', 2500, 'bTeach/b'))
        self.assertEqual((new['fam']['sib'], new['fam']['addr']), (0, 'New village'))
        self.assertEqual((new['funded'], new['pay'], new['up']), (old['funded'], old['pay'], old['up']))
        entry = AuditLog.objects.get(action='edit-yatim')
        self.assertIn('monthly 2000 to 2500', entry.detail)
        self.assertNotIn('New village', entry.detail)
        self.assertNotIn(born(12), entry.detail)
        edit()
        self.assertEqual(AuditLog.objects.filter(action='edit-yatim').count(), 1)  # nothing changed, nothing logged

    def add_document(self, client, content, name='paper.pdf', kind='death', kid='AD-006'):
        return client.post('/api/admin/document',
                           {'kid': kid, 'kind': kind, 'file': SimpleUploadedFile(name, content)})

    def test_documents_are_for_admins_only(self):
        admin = self.admin()
        for content in (b'%PDF-1.4 certificate', JPEG):
            r = self.add_document(admin, content, name='<b>paper</b>.pdf')
            self.assertEqual(r.status_code, 200, r.content)
        listed = self.state(admin)['kids'][5]['docs']
        self.assertEqual([d['kind'] for d in listed], ['death', 'death'])
        self.assertNotIn('<', listed[0]['name'])
        pdf = admin.get(f"/api/document/{listed[0]['id']}")
        self.assertEqual(pdf.content, b'%PDF-1.4 certificate')
        self.assertIn('attachment', pdf['Content-Disposition'])
        self.assertNotIn(b'SECRET-LOCATION', admin.get(f"/api/document/{listed[1]['id']}").content)

        for client in (Client(), self.donor()):
            self.assertEqual(client.get(f"/api/document/{listed[0]['id']}").status_code, 404)
            self.assertFalse(any('docs' in k for k in self.state(client)['kids']))
            self.assertEqual(self.add_document(client, b'%PDF-1.4 x').status_code, 403)

        self.assertEqual(self.post(admin, 'admin/document-remove', id=listed[0]['id']).status_code, 200)
        self.assertEqual(admin.get(f"/api/document/{listed[0]['id']}").status_code, 404)
        self.assertEqual(Document.objects.count(), 1)

    def test_unsuitable_documents_are_refused(self):
        admin = self.admin()
        for content, extra in ((b'<html>not a document</html>', {}), (b'%PDF-' + b'x' * (2 * 1024 * 1024), {}),
                               (b'%PDF-1.4', {'kind': 'secret'}), (b'%PDF-1.4', {'kid': 'AD-999'})):
            self.assertEqual(self.add_document(admin, content, **extra).status_code, 400, extra)
        self.assertEqual(Document.objects.count(), 0)

    def test_gift_where_most_needed_stays_marked_general(self):
        donor, admin = self.donor(), self.admin()
        number = self.post(donor, 'donate', type='Sadaqah', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        self.assertEqual(self.post(admin, 'admin/verify', no=number, amount=500).status_code, 200)
        row = Donation.objects.get(number=number)
        self.assertTrue(row.general)
        self.assertIsNotNone(row.yatim)  # a child was chosen
        named = self.post(donor, 'donate', kid='AD-006', type='Sadaqah', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        self.assertFalse(Donation.objects.get(number=named).general)
        shown = {d['no']: d['general'] for d in self.state(admin)['donations']}
        self.assertEqual((shown[number], shown[named]), (True, False))

    def test_photo_needs_consent_and_a_real_jpeg(self):
        admin = self.admin()
        self.assertEqual(self.post(admin, 'admin/photo', kid='AD-006', image=IMAGE).status_code, 400)
        for bad in ('data:image/png;base64,AAAA', 'data:image/jpeg;base64,AAAA', 'data:image/jpeg;base64,???'):
            self.assertEqual(self.post(admin, 'admin/photo', kid='AD-006', image=bad, consent=True).status_code, 400)
        self.assertEqual(Yatim.objects.get(code='AD-006').photo_id, '')

    def test_photo_is_only_for_admins_and_that_childs_donors(self):
        admin = self.admin()
        r = self.post(admin, 'admin/photo', kid='AD-006', image=IMAGE, consent=True)
        self.assertEqual(r.status_code, 200, r.content)
        stored = admin.get('/api/photo/AD-006')
        self.assertEqual(stored.status_code, 200)
        self.assertNotIn(b'SECRET-LOCATION', stored.content)
        shown = lambda client: 'photo' in self.state(client)['kids'][5]
        donor = self.donor()
        for client in (Client(), donor):
            self.assertEqual(client.get('/api/photo/AD-006').status_code, 404)
            self.assertFalse(shown(client))
        number = self.post(donor, 'donate', kid='AD-006', type='Zakat', via='Nagad', claimed=500, trx=self.trx()).json()['no']
        self.assertEqual(donor.get('/api/photo/AD-006').status_code, 404)  # not verified yet
        self.post(admin, 'admin/verify', no=number, amount=500)
        self.assertEqual(donor.get('/api/photo/AD-006').status_code, 200)
        self.assertTrue(shown(donor))
        self.post(admin, 'admin/photo', kid='AD-006', remove=True)
        self.assertEqual(admin.get('/api/photo/AD-006').status_code, 404)
        self.assertFalse(shown(admin))

    def test_markup_is_stripped_from_names(self):
        self.post(Client(), 'signup', name='<img src=x>Bad', login='bad@example.org',
                  password='Donor-pass-77', again='Donor-pass-77')
        self.assertNotIn('<', Donor.objects.get(user__username='bad@example.org').name)
        self.assertEqual(Donation.objects.filter(status='Pending').count(), 2)

    # ---------- security ----------
    def test_admin_password_alone_opens_nothing(self):
        kid = Yatim.objects.first().code
        client = self.password_step()
        s = self.state(client)
        self.assertIsNone(s['user'])
        self.assertEqual((s['donors'], s['donations']), ([], []))
        self.assertEqual(self.post(client, 'admin/photo', kid=kid, remove=True).status_code, 403)
        forced = Client()  # even a signed-in admin session counts for nothing without the second step
        forced.force_login(User.objects.get(username='boss@example.org'))
        self.assertIsNone(self.state(forced)['user'])
        self.assertEqual(self.post(forced, 'admin/pay').status_code, 403)

    def test_admin_code_works_once_and_the_key_is_shown_only_at_setup(self):
        self.admin()
        key = AdminKey.objects.get()
        client = self.password_step()
        self.assertEqual(self.state(client)['adminCode'], {})  # the key is never shown again
        used = security.code_at(key.secret, key.last_step)
        self.assertEqual(self.post(client, 'admin-code', code=used).status_code, 400)
        self.assertEqual(self.post(client, 'admin-code').status_code, 400)
        self.assertEqual(self.post(client, 'admin-code', code='১২৩৪৫৬').status_code, 400)
        self.assertEqual(self.post(client, 'admin-code', code=security.code_at(key.secret, key.last_step + 1)).status_code, 200)
        self.assertEqual(self.state(client)['user'], {'role': 'admin'})
        self.assertEqual(self.post(Client(), 'admin-code', code='123456').status_code, 403)

    def test_authenticator_codes_match_the_standard(self):
        secret = security.base64.b32encode(b'12345678901234567890').decode()  # examples from RFC 6238
        for moment, code in ((59, '287082'), (1111111109, '081804'), (20000000000, '353130')):
            self.assertEqual(security.code_at(secret, moment // 30), code)

    def test_admin_codes_cannot_be_guessed(self):
        self.admin()
        key, results = AdminKey.objects.get(), []
        for _ in range(8):  # 8 codes in 15 minutes, counting the setup; a new password step gives no more
            results.append(self.post(self.password_step(), 'admin-code', code='x').status_code)
        self.assertEqual(results[-2:], [400, 429])
        right = security.code_at(key.secret, key.last_step + 1)
        self.assertEqual(self.post(self.password_step(), 'admin-code', code=right).status_code, 429)

    def test_admin_is_signed_out_when_idle(self):
        admin = self.admin()
        now = security.time.time()
        with patch('portal.security.time.time', return_value=now + security.ADMIN_IDLE - 60):
            self.assertEqual(self.state(admin)['user'], {'role': 'admin'})  # activity keeps it open
        with patch('portal.security.time.time', return_value=now + 2 * security.ADMIN_IDLE):
            self.assertIsNone(self.state(admin)['user'])

    def test_lost_phone_can_be_reset(self):
        self.admin()
        call_command('reset_admin_code', 'boss@example.org', stdout=StringIO())
        self.assertIn('key', self.state(self.password_step())['adminCode'])

    def test_limits_last_their_full_time(self):
        start = models.timezone.now()
        security.count('x', 3600)
        with patch('portal.security.timezone.now', return_value=start + timedelta(minutes=59)):
            self.assertEqual(security.count('x', 3600), 2)
        with patch('portal.security.timezone.now', return_value=start + timedelta(minutes=61)):
            self.assertEqual(security.attempts('x'), 0)  # and are not extended by later tries
            self.assertEqual(security.count('x', 3600), 1)

    def test_one_account_attacked_from_many_addresses_is_protected(self):
        statuses = [Client(HTTP_X_REAL_IP=f'10.0.0.{n}').post(
            '/api/login', '{"login": "nobody@example.org", "secret": "x"}', content_type='application/json').status_code
            for n in range(61)]
        self.assertEqual((statuses[59], statuses[60]), (400, 429))

    def test_unused_signin_codes_expire_and_newer_ones_replace_them(self):
        admin = self.admin()
        made = self.post(admin, 'admin/donor', name='Code Donor', login='01711000000').json()
        started = Client()
        self.post(started, 'login', login='01711000000', secret=made['code'])
        newer = self.post(admin, 'admin/newcode', id=made['id']).json()['code']
        r = self.post(started, 'set-password', password='Fresh-pass-42', again='Fresh-pass-42')
        self.assertEqual(r.status_code, 403)  # the old code's session ends with the old code
        Donor.objects.filter(code=made['id']).update(code_issued=models.timezone.now() - timedelta(days=8))
        self.assertEqual(self.post(Client(), 'login', login='01711000000', secret=newer).status_code, 400)

    def test_browser_runs_only_the_sites_own_scripts(self):
        first, second = Client().get('/'), Client().get('/')
        nonce = security.content_policy('@').split('@')
        policy = first['Content-Security-Policy']
        self.assertTrue(policy.startswith(nonce[0]) and policy.endswith(nonce[1]))
        self.assertNotEqual(policy, second['Content-Security-Policy'])
        self.assertNotIn(b'<script>', first.content)
        api = Client().get('/api/state')
        self.assertIn("script-src 'none'", api['Content-Security-Policy'])
        self.assertEqual(api['Cache-Control'], 'private, no-store')
