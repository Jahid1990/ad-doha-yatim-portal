import json
from io import StringIO

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase

from .models import Donation, Donor, Payment, Yatim


class PortalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed', verbosity=0, stdout=StringIO())
        User.objects.create_superuser('boss@example.org', password='Boss-pass-12345')

    def setUp(self):
        cache.clear()

    def post(self, client, path, **body):
        return client.post(f'/api/{path}', json.dumps(body), content_type='application/json')

    def admin(self):
        client = Client()
        self.assertEqual(self.post(client, 'login', login='boss@example.org', secret='Boss-pass-12345').status_code, 200)
        return client

    def donor(self, login='new@example.org'):
        client = Client()
        r = self.post(client, 'signup', name='New Donor', login=login, password='Donor-pass-77', again='Donor-pass-77')
        self.assertEqual(r.status_code, 200, r.content)
        return client

    def state(self, client):
        return client.get('/api/state').json()

    def test_public_sees_no_private_records(self):
        s = self.state(Client())
        self.assertIsNone(s['user'])
        self.assertEqual((s['donors'], s['donations'], s['queue']), ([], [], []))
        self.assertEqual(len(s['kids']), 8)
        self.assertFalse(any('fam' in k for k in s['kids']))

    def test_seeded_totals_match_the_sample(self):
        kids = self.state(Client())['kids']
        self.assertEqual(sum(k['funded'] for k in kids), 159000)
        self.assertEqual(sum(p[2] for k in kids for p in k['pay']), 146500)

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
            for path in ('verify', 'reject', 'approve', 'discard', 'pay', 'yatim', 'donor', 'newcode'):
                self.assertEqual(self.post(client, f'admin/{path}').status_code, 403, path)

    def test_csrf_is_required(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.post(client, 'donate', type='Zakat', via='bKash').status_code, 403)

    def test_donation_counts_only_after_verification(self):
        before = self.state(Client())['kids'][5]['funded']
        number = self.post(self.donor(), 'donate', kid='AD-006', type='Zakat', via='bKash').json()['no']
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
        self.assertEqual(self.post(admin, 'admin/pay', kid=k['id'], head=0, amount=balance + 1).status_code, 400)
        count = Payment.objects.count()
        self.assertEqual(self.post(admin, 'admin/pay', kid=k['id'], head=0, amount=balance).status_code, 200)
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
        base = dict(name='Test T.', cls='Class 4', inst='noor', need=5000, consent=True, family=family)
        admin = self.admin()
        add = lambda **kw: self.post(admin, 'admin/yatim', **{**base, **kw}).status_code
        self.assertEqual(add(sex='boy', age=16, eligible=True), 400)
        self.assertEqual(add(sex='boy', age=14, eligible=False), 400)
        self.assertEqual(add(sex='boy', age=14, eligible=True), 200)
        self.assertEqual(add(sex='girl', age=19, eligible=True), 200)
        self.assertEqual(Yatim.objects.count(), 10)

    def test_markup_is_stripped_from_names(self):
        self.post(Client(), 'signup', name='<img src=x>Bad', login='bad@example.org',
                  password='Donor-pass-77', again='Donor-pass-77')
        self.assertNotIn('<', Donor.objects.get(user__username='bad@example.org').name)
        self.assertEqual(Donation.objects.filter(status='Pending').count(), 2)
