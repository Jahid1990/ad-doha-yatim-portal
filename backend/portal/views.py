"""JSON API behind the page. Every permission check happens here, never only in the browser."""
import base64
import hashlib
import json
import re
import secrets
import uuid
import time
from datetime import date, timedelta
from functools import wraps
from pathlib import Path

from django.conf import settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from . import security
from .models import AdminKey, AuditLog, Document, Donation, Donor, Institution, Payment, Update, Yatim
from .security import attempts, count, is_admin

FUND_TYPES = ['Sadaqah', 'Zakat', 'General']
METHODS = ['bKash', 'Nagad', 'Bangla QR', 'Bank transfer']  # what donors can choose; admins can also record cash
FAMILY = [('father', "Father's name"), ('fjob', "Father's profession"), ('fdeath', "Cause of father's death"),
          ('addr', 'Address'), ('mother', "Mother's name"), ('mjob', "Mother's profession"),
          ('sib', 'Siblings count'), ('loc', 'Current location'), ('district', 'Home district')]
CODE_LETTERS = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'  # no look-alike characters
WRONG_SIGN_IN = 'Mobile number or email, or password, is not correct.'
TOO_MANY = 'Too many attempts. Try again later.'
BROKEN = 'Something went wrong. Try again.'
BAD_PHOTO = 'The photo could not be accepted.'
PHOTO_PREFIX = 'data:image/jpeg;base64,'
PHOTO_MAX = 40_000  # bytes; the page shrinks photos to fit
CODE_DAYS = 7  # an unused sign-in code stops working after this
DOC_KINDS = ['death', 'birth', 'guardian-id', 'guardianship', 'consent', 'school', 'other']
DOC_MAX = 2 * 1024 * 1024  # bytes; nginx allows a little more on the upload address only
DOC_LIMIT = 15  # per child
BAD_DOC = 'Use a PDF, JPG or PNG file.'


class Refused(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def client_ip(request):
    # gunicorn listens on this machine only, so this header can only come from nginx
    return request.META.get('HTTP_X_REAL_IP') or request.META.get('REMOTE_ADDR', '')


def api(role=None, hourly=None, upload=False):
    """POST endpoint taking and returning JSON.

    role: None (anyone), 'donor' or 'admin'. hourly: most calls per visitor address in an hour.
    upload: takes a form with a file instead of JSON.
    """
    def wrap(view):
        @require_POST
        @wraps(view)
        def inner(request):
            try:
                if role == 'admin' and not is_admin(request):
                    raise Refused('This page is for admins', 403)
                if role == 'donor' and not donor_of(request):
                    raise Refused('Sign in first.', 403)
                # counted outside the transaction, so a refused attempt still counts
                if hourly and count(f'{view.__name__}:{client_ip(request)}', 3600) > hourly:
                    raise Refused(TOO_MANY, 429)
                try:
                    body = request.POST.dict() if upload else json.loads(request.body or b'{}')
                except ValueError:
                    body = None
                if not isinstance(body, dict):
                    raise Refused(BROKEN)
                with transaction.atomic():
                    return JsonResponse(view(request, body) or {})
            except Refused as problem:
                return JsonResponse({'error': str(problem)}, status=problem.status)
        return inner
    return wrap


# ---------- helpers ----------
def clean(value, length=60):
    return re.sub(r'[<>&"\'`\\]', '', str(value or '')).strip()[:length]


def whole(value):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 100_000_000 else None


def norm_login(value):
    value = str(value or '').strip().lower()[:80]
    if '@' in value:
        return value
    return re.sub(r'^\+?88(?=01\d{9}$)', '', re.sub(r'[\s-]', '', value))  # +880 1… is the same number as 01…


def taka(n):
    s = str(n)
    head, tail = s[:-3], s[-3:]
    head = re.sub(r'(?<=\d)(?=(\d\d)+$)', ',', head)  # lakh grouping
    return '৳' + (f'{head},{tail}' if head else tail)


def today():
    return timezone.localdate()


def donor_of(request):
    if not request.user.is_authenticated or request.user.is_staff:
        return None
    return Donor.objects.filter(user=request.user).first()


def log(request, action, detail):
    actor = request.user.get_username() if request.user.is_authenticated else 'guest'
    AuditLog.objects.create(actor=actor, action=action, detail=detail[:200])


def numbered(model, field, pattern, offset=0, **values):
    """Create a row whose public number comes from its database id, so two can never collide."""
    row = model.objects.create(**{field: uuid.uuid4().hex}, **values)
    setattr(row, field, pattern.format(row.pk + offset))
    row.save(update_fields=[field])
    return row


def password_problem(password, again, user=None):
    if len(password) < 8 or not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password):
        return 'Use at least 8 characters, with a letter and a number.'
    if password != again:
        return 'The two new passwords do not match.'
    try:
        validate_password(password, user)
    except ValidationError:
        return 'That password is too common. Choose another.'
    return ''


def login_problem(value):
    if not re.fullmatch(r'01\d{9}', value) and not re.fullmatch(r'[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}', value):
        return 'Enter an 11-digit mobile number (01…) or an email address.'
    if User.objects.filter(username__iexact=value).exists():
        return 'That mobile number or email already has an account.'
    return ''


def create_donor(name, username, password=None, self_signup=False):
    try:
        user = User.objects.create_user(username=username, password=password)
    except IntegrityError:
        raise Refused('That mobile number or email already has an account.')
    return numbered(Donor, 'code', 'D-{:03d}', user=user, name=name,
                    self_signup=self_signup, prefs=[True, True, False])


def issue_code(donor):
    code = ''.join(secrets.choice(CODE_LETTERS) for _ in range(8))
    donor.signin_code, donor.code_issued = make_password(code), timezone.now()
    donor.save(update_fields=['signin_code', 'code_issued'])
    donor.user.set_unusable_password()  # a new code also cancels the old password
    donor.user.save(update_fields=['password'])
    return code


def funded(yatim):
    return Donation.objects.filter(yatim=yatim, status='Verified').aggregate(t=Sum('amount'))['t'] or 0


def paid(yatim):
    return Payment.objects.filter(yatim=yatim, cancelled=False).aggregate(t=Sum('amount'))['t'] or 0


def still_needed(yatim):
    # money already paid out covered past months, so only money in hand counts towards the months ahead
    return max(0, yatim.budget - (funded(yatim) - paid(yatim)))


# ---------- reading ----------
@ensure_csrf_cookie
@require_GET
def index(request):
    page = (settings.SITE_DIR / 'index.html').read_text(encoding='utf-8')
    head, tag, tail = page.rpartition('</body>')
    # the address changes with the script, so a browser never runs an old copy against a new page
    version = hashlib.sha256((Path(__file__).parent / 'static' / 'server.js').read_bytes()).hexdigest()[:12]
    nonce = secrets.token_urlsafe(16)  # new on every visit; the browser runs only scripts that carry it
    head = head.replace('<script>', f'<script nonce="{nonce}">')
    response = HttpResponse(f'{head}<script nonce="{nonce}" src="/static/server.js?v={version}"></script>\n{tag}{tail}')
    response['Cache-Control'] = 'no-cache'
    response['Content-Security-Policy'] = security.content_policy(nonce)
    return response


def donor_row(d, full):
    row = {'id': d.code, 'name': d.name, 'login': d.user.username}
    if full:
        row.update(pw=True if d.user.has_usable_password() else None,
                   code=True if d.signin_code else None, self=d.self_signup, prefs=d.prefs)
    return row


@ensure_csrf_cookie
@require_GET
def state(request):
    """Only what this visitor is allowed to see."""
    admin = is_admin(request)
    me = donor_of(request)
    pending = None if request.user.is_authenticated else code_holder(request)
    waiting = waiting_admin(request)

    totals = dict(Donation.objects.filter(status='Verified', yatim__isnull=False)
                  .values_list('yatim').annotate(t=Sum('amount')))
    payments, updates, spent = {}, {}, {}
    for p in Payment.objects.order_by('date', 'pk'):
        if not p.cancelled:  # totals per month and purpose, for everyone
            spent.setdefault(f'{p.date:%Y-%m}', [0, 0, 0, 0])[p.head] += p.amount
        payments.setdefault(p.yatim_id, []).append([p.date.isoformat(), p.head, p.amount, p.receipt, p.cancelled]
                                                   + ([p.cancel_reason] if admin else []))
    received = {}  # per month, for the public chart
    for day, amount in Donation.objects.filter(status='Verified').values_list('date', 'amount'):
        received[f'{day:%Y-%m}'] = received.get(f'{day:%Y-%m}', 0) + amount
    for u in Update.objects.filter(approved=True).order_by('-date', '-pk'):
        updates.setdefault(u.yatim_id, []).append([u.date.isoformat(), u.text])

    mine = set(Donation.objects.filter(donor=me, status='Verified').values_list('yatim_id', flat=True)) if me else set()
    documents = {}
    if admin:
        for d in Document.objects.defer('data').order_by('pk'):
            documents.setdefault(d.yatim_id, []).append(
                {'id': d.pk, 'kind': d.kind, 'name': d.name, 'date': timezone.localdate(d.added).isoformat()})
    kids = []
    for y in Yatim.objects.defer('photo').order_by('pk'):
        if not admin and y.pk not in mine:
            # visitors get nothing that could identify the child, not even hidden in the data
            kids.append({'id': y.code, 'sex': y.sex, 'band': y.age_band, 'level': y.level, 'monthly': y.monthly,
                         'budget': y.budget, 'ended': not y.months, 'funded': totals.get(y.pk, 0),
                         'paid': sum(p[2] for p in payments.get(y.pk, []) if not p[4])})
            continue
        kid = {'id': y.code, 'name': y.name, 'sex': y.sex, 'age': y.age, 'months': y.months, 'cls': y.cls, 'inst': y.institution_id,
               'monthly': y.monthly, 'funded': totals.get(y.pk, 0), 'dream': y.dream, 'att': y.attendance,
               'res': y.results, 'pay': payments.get(y.pk, []), 'up': updates.get(y.pk, [])}
        if admin:
            kid['dob'] = y.dob.isoformat()
            kid['fam'] = y.family
            kid['docs'] = documents.get(y.pk, [])
        if y.photo_id and (admin or y.pk in mine):
            kid['photo'] = f'/api/photo/{y.code}?v={y.photo_id}'
        kids.append(kid)

    institutions = {}
    if admin:
        institutions = {i.code: [i.name, i.district, i.area, i.phone, i.email] for i in Institution.objects.all()}
    elif mine:  # a donor learns the name of their own child's institution, not where it is
        institutions = {i.code: [i.name, '', '', '', ''] for i in Institution.objects.filter(yatim__in=mine)}

    donations = Donation.objects.select_related('donor', 'yatim').order_by('-date', '-pk')
    if not admin:
        donations = donations.filter(donor=me) if me else donations.none()
    if admin:
        donors = [donor_row(d, True) for d in Donor.objects.select_related('user').order_by('pk')]
    elif me:
        donors = [donor_row(me, True)]
    else:
        donors = [donor_row(pending, False)] if pending else []

    return JsonResponse({
        'user': {'role': 'admin'} if admin else {'role': 'donor', 'id': me.code} if me else None,
        'mustChange': pending.code if pending else None,
        'adminCode': admin_code_step(request, waiting) if waiting else None,
        'today': today().isoformat(),
        'bkash': settings.BKASH_NUMBER,
        'received': received,
        'spent': spent,
        'inst': institutions,
        'kids': kids,
        'donations': [{'no': d.number, 'date': d.date.isoformat(), 'donor': d.donor_name,
                       'did': d.donor.code if d.donor else None, 'kid': d.yatim.code if d.yatim else None,
                       'amt': d.amount, 'type': d.fund_type, 'via': d.method, 'status': d.status, 'general': d.general,
                       'trx': d.trx, 'claimed': d.claimed, **({'reason': d.cancel_reason} if admin else {})}
                      for d in donations],
        'donors': donors,
        'queue': [{'id': u.pk, 'kid': u.yatim.code, 'text': u.text}
                  for u in Update.objects.filter(approved=False).select_related('yatim').order_by('pk')] if admin else [],
    })


@require_GET
def photo_file(request, code):
    """A child's photo, for admins and donors with a verified gift to that child. Others learn nothing."""
    yatim = Yatim.objects.filter(code=code).exclude(photo_id='').first()
    donor = donor_of(request)
    allowed = yatim and (is_admin(request) or donor and
                         Donation.objects.filter(donor=donor, yatim=yatim, status='Verified').exists())
    if not allowed:
        return HttpResponse(status=404)
    response = HttpResponse(bytes(yatim.photo), content_type='image/jpeg')
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
def document_file(request, pk):
    """A child's document, for admins only. Always downloaded, never shown inside the site."""
    row = Document.objects.select_related('yatim').filter(pk=pk).first() if is_admin(request) else None
    if not row:
        return HttpResponse(status=404)
    log(request, 'open-document', f'{row.yatim.code} {row.kind} #{row.pk}')
    ending = 'pdf' if row.content_type == 'application/pdf' else 'jpg'
    response = HttpResponse(bytes(row.data), content_type=row.content_type)
    response['Content-Disposition'] = f'attachment; filename="{row.yatim.code}-{row.kind}-{row.pk}.{ending}"'
    response['Cache-Control'] = 'private, no-store'
    return response


# ---------- accounts ----------
def usable_code(donor):
    return donor.signin_code and timezone.now() < donor.code_issued + timedelta(days=CODE_DAYS)


def code_holder(request):
    """The donor who signed in with a code and must now set a password. A newer code replaces the older one."""
    pk, code = request.session.get('set_password_for') or (None, '')
    donor = Donor.objects.filter(pk=pk).first()
    return donor if donor and usable_code(donor) and donor.signin_code == code else None


def waiting_admin(request):
    """The admin whose password was right and who must now enter a code from their phone."""
    given = request.session.get('admin_waiting')
    if not given or given['until'] < time.time():
        return None
    user = User.objects.filter(pk=given['user'], is_staff=True, is_active=True).first()
    return user if user and user.get_session_auth_hash() == given['hash'] else None  # not after a password change


def admin_code_step(request, user):
    if security.admin_key(user):
        return {}
    return security.setup_details(request.session['admin_waiting']['secret'], user.get_username())


def log_admin(request, user, action):
    AuditLog.objects.create(actor=user.get_username(), action=action, detail=f'from {client_ip(request)}'[:200])


@require_POST
def sign_in(request):
    """Not wrapped in @api, so failed attempts are counted outside any transaction."""
    try:
        body = json.loads(request.body)
        raw, secret = str(body['login']).strip()[:150], str(body['secret'])[:128]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({'error': WRONG_SIGN_IN}, status=400)
    username = norm_login(raw)
    address = client_ip(request)
    # wrong tries allowed: per address, per address and account, and per account from all addresses together
    keys = [(f'fail-ip:{address}', 30, 15 * 60), (f'fail-id:{address}:{username}', 6, 15 * 60),
            (f'fail-account:{username}', 60, 60 * 60)]
    if any(attempts(key) >= most for key, most, _ in keys):
        return JsonResponse({'error': TOO_MANY}, status=429)
    request.session.pop('set_password_for', None)
    request.session.pop('admin_waiting', None)

    account = User.objects.filter(username=raw).first() or User.objects.filter(username=username).first()
    donor = Donor.objects.filter(user=account).first() if account else None
    if donor and usable_code(donor) and check_password(secret.strip().upper(), donor.signin_code):
        logout(request)
        request.session['set_password_for'] = [donor.pk, donor.signin_code]  # not signed in until a password is set
        return JsonResponse({})
    user = authenticate(request, username=account.username if account else username, password=secret)
    if user and user.is_staff:
        logout(request)
        request.session['admin_waiting'] = {  # not signed in until the code from their phone is right
            'user': user.pk, 'hash': user.get_session_auth_hash(), 'until': time.time() + 10 * 60,
            'secret': security.new_secret()}
        return JsonResponse({})
    if user:
        login(request, user)
        return JsonResponse({})
    for key, _, seconds in keys:
        count(key, seconds)
    if account and account.is_staff:
        log_admin(request, account, 'sign-in-failed')
    return JsonResponse({'error': WRONG_SIGN_IN}, status=400)


@require_POST
def admin_code(request):
    """The second step for admins. Not wrapped in @api, so wrong codes are counted outside any transaction."""
    user = waiting_admin(request)
    if not user:
        return JsonResponse({'error': 'Sign in again.'}, status=403)
    if count(f'admin-code:{user.pk}', 15 * 60) > 8:
        return JsonResponse({'error': TOO_MANY}, status=429)
    try:
        code = re.sub(r'\s', '', str(json.loads(request.body)['code']))[:10]
    except (ValueError, KeyError, TypeError):
        code = ''
    with transaction.atomic():
        key = AdminKey.objects.select_for_update().filter(user=user).first()
        secret = key.secret if key else request.session['admin_waiting']['secret']
        step = security.matching_step(secret, code, key.last_step if key else 0)
        if step and key:
            key.last_step = step
            key.save(update_fields=['last_step'])
        elif step:  # the first right code proves the phone is set up
            AdminKey.objects.create(user=user, secret=secret, last_step=step)
    if not step:
        log_admin(request, user, 'admin-code-failed')
        return JsonResponse({'error': 'That code is not correct. Enter the newest one.'}, status=400)
    request.session.pop('admin_waiting')
    login(request, user)
    request.session['code_ok'], request.session['seen'] = True, int(time.time())
    log_admin(request, user, 'admin-sign-in' if key else 'admin-code-set-up')
    return JsonResponse({})


@api()
def sign_out(request, body):
    logout(request)


@api(hourly=5)
def sign_up(request, body):
    name, username = clean(body.get('name')), norm_login(body.get('login'))
    password, again = str(body.get('password', ''))[:128], str(body.get('again', ''))[:128]
    if len(name) < 2:
        raise Refused('Enter your name.')
    problem = login_problem(username) or password_problem(password, again)
    if problem:
        raise Refused(problem)
    donor = create_donor(name, username, password, self_signup=True)
    login(request, donor.user)
    log(request, 'sign-up', donor.code)


@api(hourly=20)
def set_first_password(request, body):
    donor = code_holder(request)
    if not donor:
        raise Refused('Sign in with your code again.', 403)
    password = str(body.get('password', ''))[:128]
    problem = password_problem(password, str(body.get('again', ''))[:128], donor.user)
    if not problem and check_password(password.upper(), donor.signin_code):
        problem = 'Choose a password that is not the code.'
    if problem:
        raise Refused(problem)
    donor.user.set_password(password)
    donor.user.save(update_fields=['password'])
    donor.signin_code = ''
    donor.save(update_fields=['signin_code'])
    request.session.pop('set_password_for', None)
    login(request, donor.user)


@api('donor', hourly=10)
def change_password(request, body):
    old, new = str(body.get('old', ''))[:128], str(body.get('password', ''))[:128]
    if not request.user.check_password(old):
        raise Refused('Your current password is not correct.')
    problem = password_problem(new, str(body.get('again', ''))[:128], request.user)
    if not problem and new == old:
        problem = 'The new password must differ from the current one.'
    if problem:
        raise Refused(problem)
    request.user.set_password(new)
    request.user.save(update_fields=['password'])
    update_session_auth_hash(request, request.user)


@api('donor')
def save_prefs(request, body):
    prefs = body.get('prefs')
    if not isinstance(prefs, list) or len(prefs) != 3:
        raise Refused(BROKEN)
    donor = donor_of(request)
    donor.prefs = [bool(p) for p in prefs]
    donor.save(update_fields=['prefs'])


# ---------- donations ----------
def past_date(value):
    try:
        day = date.fromisoformat(str(value or ''))
    except ValueError:
        return None
    return day if date(2000, 1, 1) <= day <= today() else None


def clean_trx(body):
    return re.sub(r'\s', '', str(body.get('trx') or '')).upper()


def good_trx(method, trx):
    # bKash and Nagad use short codes; banks have their own formats
    return re.fullmatch(r'[A-Z0-9]{8,12}' if method in ('bKash', 'Nagad') else r'[A-Z0-9/-]{4,30}', trx)


@api(hourly=10)
def donate(request, body):
    """Records an intention to give. No money moves; an admin verifies what arrived."""
    fund_type, method, code = body.get('type'), body.get('via'), body.get('kid')
    if fund_type not in FUND_TYPES or method not in METHODS:
        raise Refused(BROKEN)
    yatim = None
    if code:
        yatim = Yatim.objects.filter(code=str(code)[:40]).first()
        if not yatim:
            raise Refused('Profile not found.')
        if not yatim.months:
            raise Refused('Support for this child has ended.')
    claimed, trx = whole(body.get('claimed')), clean_trx(body)
    if not claimed:
        raise Refused('Enter the amount you sent, in whole taka.')
    if not good_trx(method, trx):
        raise Refused('Enter the transaction ID or reference number from your payment.')
    donor = donor_of(request)
    try:
        with transaction.atomic():
            row = numbered(Donation, 'number', 'DN-{:04d}', offset=200, date=today(), donor=donor,
                           donor_name=donor.name if donor else 'Guest donor', yatim=yatim, general=yatim is None,
                           fund_type=fund_type, method=method, trx=trx, claimed=claimed)
    except IntegrityError:
        raise Refused('This transaction ID has already been submitted.')
    log(request, 'donate', row.number)
    return {'no': row.number}


@api('admin')
def record_donation(request, body):
    """A gift that has already arrived, such as cash or one from before the donor had an account. Counts at once."""
    fund_type, method, amount, trx = body.get('type'), body.get('via'), whole(body.get('amount')), clean_trx(body)
    if fund_type not in FUND_TYPES or method not in METHODS + ['Cash']:
        raise Refused(BROKEN)
    code = str(body.get('donor') or '')[:40]
    donor = Donor.objects.filter(code=code).first()
    if not donor and code != 'guest':
        raise Refused('Choose a donor, or Guest donor.')
    if not amount:
        raise Refused('Enter the amount received, in whole taka.')
    received = past_date(body.get('date'))
    if not received:
        raise Refused('Enter the date the gift was received. It cannot be in the future.')
    if trx and not good_trx(method, trx):
        raise Refused('That transaction ID does not look right for this method. Correct it or leave it empty.')
    yatims = list(Yatim.objects.select_for_update().order_by('pk'))
    if not yatims:
        raise Refused('Add a yatim before recording a gift.')
    chosen = str(body.get('kid') or '')
    yatim = next((y for y in yatims if y.code == chosen), None) if chosen else max(yatims, key=still_needed)
    if not yatim:
        raise Refused('Profile not found.')
    gap = still_needed(yatim)  # nothing once support has ended
    if amount > gap:
        raise Refused(f'{yatim.name} needs only {taka(gap)}. Enter a smaller amount or choose another child.')
    try:
        with transaction.atomic():
            row = numbered(Donation, 'number', 'DN-{:04d}', offset=200, date=received, donor=donor,
                           donor_name=donor.name if donor else 'Guest donor', yatim=yatim, general=not chosen,
                           fund_type=fund_type, method=method, trx=trx, amount=amount, status='Verified')
    except IntegrityError:
        raise Refused('This transaction ID has already been submitted.')
    log(request, 'record-donation', f'{row.number} {donor.code if donor else "guest"} {yatim.code} {amount}')
    return {'msg': f'{row.number} recorded for {yatim.name}: {taka(amount)} received'}


def pending_donation(body):
    row = Donation.objects.select_for_update().filter(number=str(body.get('no', ''))[:40], status='Pending').first()
    if not row:
        raise Refused('This donation is no longer waiting.')
    return row


@api('admin')
def verify(request, body):
    row = pending_donation(body)
    yatims = list(Yatim.objects.select_for_update().order_by('pk'))
    if not yatims:
        raise Refused('Add a yatim before verifying a gift to the general fund.')
    yatim = next((y for y in yatims if y.pk == row.yatim_id), None) or max(yatims, key=still_needed)
    amount = row.amount if row.amount is not None else whole(body.get('amount'))
    if not amount:
        raise Refused(f'Enter the amount received for {row.number}, then verify.')
    if not yatim.months:
        raise Refused(f'Support for {yatim.name} has ended. Reject this one or arrange a transfer with the donor.')
    gap = still_needed(yatim)
    if amount > gap:
        raise Refused(f'{yatim.name} needs only {taka(gap)}. Reject this one or arrange a transfer with the donor.')
    row.amount, row.yatim, row.status = amount, yatim, 'Verified'
    row.save(update_fields=['amount', 'yatim', 'status'])
    log(request, 'verify', f'{row.number} {yatim.code} {amount}')
    return {'msg': f'{row.number} verified for {yatim.name}: {taka(amount)} added'}


@api('admin')
def reject(request, body):
    row = pending_donation(body)
    row.status = 'Rejected'
    row.save(update_fields=['status'])
    log(request, 'reject', row.number)
    return {'msg': f'{row.number} rejected.'}


# ---------- updates and payments ----------
def waiting_update(body):
    row = Update.objects.select_for_update().filter(pk=whole(body.get('id')), approved=False).first()
    if not row:
        raise Refused('Nothing is waiting.')
    return row


@api('admin')
def approve(request, body):
    row = waiting_update(body)
    row.approved, row.date = True, today()
    row.save(update_fields=['approved', 'date'])
    log(request, 'approve', str(row.pk))
    return {'msg': f"Published on {row.yatim.name}'s profile."}


@api('admin')
def discard(request, body):
    row = waiting_update(body)
    log(request, 'discard', row.text)
    row.delete()
    return {'msg': 'Update discarded.'}


@api('admin')
def pay(request, body):
    yatim = Yatim.objects.select_for_update().filter(code=str(body.get('kid', ''))[:40]).first()
    if not yatim:
        raise Refused('Profile not found.')
    amount, head, balance = whole(body.get('amount')), whole(body.get('head')), funded(yatim) - paid(yatim)
    if head not in (0, 1, 2, 3) or not amount or amount > balance:
        raise Refused(f'Enter a whole amount from 1 to {balance}.')
    day = past_date(body.get('date'))
    if not day:
        raise Refused('Enter the date the money was paid. It cannot be in the future.')
    row = numbered(Payment, 'receipt', f'RC-{day:%y}' + '{:03d}', date=day, yatim=yatim,
                   head=head, amount=amount)
    log(request, 'pay', f'{row.receipt} {yatim.code} {amount}')
    return {'msg': f'{row.receipt} recorded for {yatim.name}: {taka(amount)} paid'}


@api('admin')
def cancel(request, body):
    """Correct a gift or payment entered by mistake. The row stays on record with the reason, but is not counted."""
    number, reason = str(body.get('no') or '')[:40], clean(body.get('reason'), 120)
    gift = Donation.objects.filter(number=number, status='Verified').first()
    entry = gift or Payment.objects.filter(receipt=number, cancelled=False).first()
    if not entry:
        raise Refused('Nothing to cancel here.')
    if len(reason) < 3:
        raise Refused('Write a short reason.')
    # the same lock as paying and verifying, so the balance cannot change in between
    yatim = Yatim.objects.select_for_update().get(pk=entry.yatim_id)
    entry.refresh_from_db()
    if entry.status != 'Verified' if gift else entry.cancelled:
        raise Refused('Nothing to cancel here.')
    if gift:
        if funded(yatim) - paid(yatim) < gift.amount:
            raise Refused(f'The money for {yatim.name} has already been paid out. Cancel the payment first.')
        gift.status, gift.cancel_reason = 'Cancelled', reason
        gift.save(update_fields=['status', 'cancel_reason'])
    else:
        entry.cancelled, entry.cancel_reason = True, reason
        entry.save(update_fields=['cancelled', 'cancel_reason'])
    log(request, 'cancel', f'{number} {yatim.code} {entry.amount}: {reason}')
    return {'msg': f'{number} cancelled.'}


# ---------- admin registers ----------
def clean_jpeg(data, most=PHOTO_MAX, longest=800, problem=BAD_PHOTO):
    """Accept a small JPEG only, and drop embedded details such as location (EXIF) and comments."""
    if len(data) > most or data[:2] != b'\xff\xd8' or data[-2:] != b'\xff\xd9':
        raise Refused(problem)
    kept, i, size = bytearray(data[:2]), 2, None
    while i + 4 <= len(data) and data[i] == 0xFF:
        marker, end = data[i + 1], i + 2 + int.from_bytes(data[i + 2:i + 4], 'big')
        if marker == 0xDA:  # the picture itself starts here
            if not size or not all(0 < side <= longest for side in size):
                break
            return bytes(kept + data[i:])
        if end < i + 4 or end > len(data):
            break
        if marker in (0xC0, 0xC1, 0xC2):
            size = (int.from_bytes(data[i + 5:i + 7], 'big'), int.from_bytes(data[i + 7:i + 9], 'big'))
        if not (0xE1 <= marker <= 0xEF or marker == 0xFE):
            kept += data[i:end]
        i = end
    raise Refused(problem)


@api('admin', upload=True)
def add_document(request, body):
    yatim = Yatim.objects.select_for_update().defer('photo').filter(code=body.get('kid', '')[:40]).first()
    if not yatim:
        raise Refused('Profile not found.')
    kind, file = body.get('kind'), request.FILES.get('file')
    if kind not in DOC_KINDS or not file:
        raise Refused('Choose a file.')
    if file.size > DOC_MAX:
        raise Refused('That PDF is too large. Use one under 2 MB.')
    if Document.objects.filter(yatim=yatim).count() >= DOC_LIMIT:
        raise Refused('This child already has 15 documents. Remove one first.')
    data = file.read()
    if data.startswith(b'%PDF-'):
        content_type = 'application/pdf'
    elif data.startswith(b'\xff\xd8\xff'):  # the page turns PNG pictures into JPEG before sending
        data, content_type = clean_jpeg(data, DOC_MAX, 2000, BAD_DOC), 'image/jpeg'
    else:
        raise Refused(BAD_DOC)
    row = Document.objects.create(yatim=yatim, kind=kind, name=clean(file.name, 80) or 'document',
                                  content_type=content_type, size=len(data), data=data)
    log(request, 'add-document', f'{yatim.code} {kind} #{row.pk}')
    return {'msg': 'Document added.'}


@api('admin')
def remove_document(request, body):
    row = Document.objects.select_for_update().defer('data').filter(pk=whole(body.get('id'))).first()
    if not row:
        raise Refused('That document is no longer there.')
    log(request, 'remove-document', f'{row.yatim.code} {row.kind} #{row.pk}')
    row.delete()
    return {'msg': 'Document removed.'}


@api('admin')
def set_photo(request, body):
    yatim = Yatim.objects.select_for_update().filter(code=str(body.get('kid', ''))[:40]).first()
    if not yatim:
        raise Refused('Profile not found.')
    if body.get('remove') is True:
        yatim.photo, yatim.photo_id, message = b'', '', 'Photo removed.'
    else:
        if body.get('consent') is not True:
            raise Refused('Confirm the guardian has agreed.')
        image = str(body.get('image', ''))
        if not image.startswith(PHOTO_PREFIX):
            raise Refused(BAD_PHOTO)
        try:
            data = base64.b64decode(image[len(PHOTO_PREFIX):], validate=True)
        except ValueError:
            raise Refused(BAD_PHOTO)
        yatim.photo, yatim.photo_id, message = clean_jpeg(data), secrets.token_hex(8), 'Photo saved.'
    yatim.save(update_fields=['photo', 'photo_id'])
    log(request, 'photo', f'{yatim.code} {message}')
    return {'msg': message}


def clean_institution(value, length=100):
    # keeps "School & College" and "Girls' School" readable, as the page does
    return clean(str(value or '').replace('&', 'and').replace("'", '’'), length)


def typed_institution(request, body):
    """The institution typed on the child's form: the one on record if it is known, otherwise a new one."""
    name, district = clean_institution(body.get('inst')), clean_institution(body.get('instDistrict'), 60)
    if not name:
        raise Refused('Enter the name of the institution.')
    same = lambda a, b: clean_institution(a).lower() == b.lower()
    known = [i for i in Institution.objects.all() if same(i.name, name)]
    if district:
        known = [i for i in known if same(i.district, district)]
    if known and (district or len(known) == 1):
        return known[0]
    if not district:
        raise Refused('This institution is not on record yet. Enter its district too.')
    row = Institution.objects.create(code=f'i-{secrets.token_hex(4)}', name=name, district=district)
    log(request, 'add-institution', f'{row.code} {row.name}')
    return row  # undone with everything else if the child's details are refused


def yatim_details(request, body):
    """The fields checked the same way when a child is added or edited."""
    name, cls, sex = clean(body.get('name'), 30), clean(body.get('cls'), 12), body.get('sex')
    monthly = whole(body.get('monthly'))
    try:
        dob = date.fromisoformat(str(body.get('dob', '')))
    except ValueError:
        dob = None
    institution = typed_institution(request, body)
    if not name or not cls or sex not in ('boy', 'girl') \
            or not dob or not 4 <= Yatim(dob=dob).age <= 99 or monthly is None or monthly < 100:
        raise Refused('Fill in every field. Age 4 or more, monthly need at least ৳100.')
    return {'name': name, 'cls': cls, 'sex': sex, 'dob': dob, 'monthly': monthly, 'institution': institution}


def family_record(body):
    given = body.get('family') if isinstance(body.get('family'), dict) else {}
    family = {key: clean(given.get(key), 150 if key == 'addr' else 60) for key, _ in FAMILY}
    for key, label in FAMILY:
        if not family[key]:
            raise Refused(f'Fill in {label}. Write "Unknown" if it is not known.')
    siblings = whole(family['sib'])
    if siblings is None or siblings > 20:
        raise Refused('Siblings count must be a whole number from 0 to 20.')
    family['sib'] = siblings
    return family


@api('admin')
def add_yatim(request, body):
    details = yatim_details(request, body)
    if not Yatim(sex=details['sex'], dob=details['dob']).months:
        raise Refused('Support ends at 12 for boys and 18 for girls, so this child cannot be added.')
    if body.get('eligible') is not True:
        raise Refused('Confirm that the child is eligible.')
    family = family_record(body)
    if body.get('consent') is not True:
        raise Refused('Consent and verification are required before a profile is added.')
    yatim = numbered(Yatim, 'code', 'AD-{:03d}', dream='Not recorded yet', family=family, **details)
    Update.objects.create(yatim=yatim, date=today(), approved=True,
                          text='Verified and enrolled in the programme. Waiting for a sponsor.')
    log(request, 'add-yatim', yatim.code)
    return {'msg': f'{yatim.code} added.'}


@api('admin')
def edit_yatim(request, body):
    yatim = Yatim.objects.select_for_update().defer('photo').filter(code=str(body.get('kid', ''))[:40]).first()
    if not yatim:
        raise Refused('Profile not found.')
    new = yatim_details(request, body)  # a child whose support has ended stays on record and can still be corrected
    new['family'] = family_record(body)
    new['dream'] = clean(body.get('dream'), 100) or 'Not recorded yet'
    changed = [field for field, value in new.items() if getattr(yatim, field) != value]
    if changed:
        # which fields changed, never the private values; the monthly need is money, so its figures are kept
        detail = f'{yatim.code} {", ".join(changed)}'
        if 'monthly' in changed:
            detail += f' (monthly {yatim.monthly} to {new["monthly"]})'
        for field in changed:
            setattr(yatim, field, new[field])
        yatim.save(update_fields=changed)
        log(request, 'edit-yatim', detail)
    return {'msg': f'{yatim.code} saved.'}


@api('admin')
def add_donor(request, body):
    name, username = clean(body.get('name')), norm_login(body.get('login'))
    if len(name) < 2:
        raise Refused("Enter the donor's name.")
    problem = login_problem(username)
    if problem:
        raise Refused(problem)
    donor = create_donor(name, username)
    log(request, 'add-donor', donor.code)
    return {'id': donor.code, 'code': issue_code(donor)}


@api('admin')
def edit_donor(request, body):
    donor = Donor.objects.select_for_update().filter(code=str(body.get('id', ''))[:40]).first()
    if not donor:
        raise Refused('Profile not found.')
    name, username, changed = clean(body.get('name')), norm_login(body.get('login')), []
    if len(name) < 2:
        raise Refused("Enter the donor's name.")
    if username != donor.user.username:
        problem = login_problem(username)
        if problem:
            raise Refused(problem)
        donor.user.username = username
        try:
            with transaction.atomic():
                donor.user.save(update_fields=['username'])
        except IntegrityError:
            raise Refused('That mobile number or email already has an account.')
        changed.append('sign-in ID')
    if name != donor.name:
        donor.name = name
        donor.save(update_fields=['name'])
        Donation.objects.filter(donor=donor).update(donor_name=name)
        changed.append('name')
    if changed:
        log(request, 'edit-donor', f'{donor.code} {", ".join(changed)}')  # what changed, not the private values
    return {'msg': f'{donor.code} saved.'}


@api('admin')
def new_code(request, body):
    donor = Donor.objects.select_for_update().filter(code=str(body.get('id', ''))[:40]).first()
    if not donor:
        raise Refused('Profile not found.')
    log(request, 'new-code', donor.code)
    return {'id': donor.code, 'code': issue_code(donor)}
