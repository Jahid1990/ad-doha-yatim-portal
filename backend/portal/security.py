"""Limits on repeated attempts, the admin's second sign-in step, and headers that restrict the browser."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import timedelta
from urllib.parse import quote

import segno
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import AdminKey, Attempt

ADMIN_IDLE = 60 * 60  # seconds without activity before an admin must sign in again
STEP = 30  # seconds each authenticator code lasts


# ---------- limits ----------
def hashed(key):
    return hashlib.sha256(key.encode()).hexdigest()  # so addresses and phone numbers are not stored


def attempts(key):
    row = Attempt.objects.filter(key=hashed(key), until__gt=timezone.now()).first()
    return row.count if row else 0


def count(key, seconds):
    """Add one attempt and return the total since the first one. The period is fixed: it never restarts early."""
    now = timezone.now()
    with transaction.atomic():
        Attempt.objects.filter(until__lte=now).delete()
        row, _ = Attempt.objects.get_or_create(key=hashed(key), defaults={'until': now + timedelta(seconds=seconds)})
        Attempt.objects.filter(pk=row.pk).update(count=F('count') + 1)
        row.refresh_from_db()
    return row.count


# ---------- authenticator codes (RFC 6238, as used by Google Authenticator and similar apps) ----------
def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret, step):
    digest = hmac.new(base64.b32decode(secret), struct.pack('>Q', step), hashlib.sha1).digest()
    start = digest[-1] & 15
    return f'{(int.from_bytes(digest[start:start + 4], "big") & 0x7FFFFFFF) % 1_000_000:06d}'


def matching_step(secret, code, after=0):
    """The time step this code belongs to, or None. A code already used, or older than one used, never matches."""
    now = int(time.time()) // STEP
    for step in (now, now - 1, now + 1):  # allows for a slightly wrong clock
        if step > after and hmac.compare_digest(code_at(secret, step).encode(), code.encode()):
            return step
    return None


def setup_details(secret, username):
    link = f'otpauth://totp/{quote("Ad-Doha:" + username)}?secret={secret}&issuer=Ad-Doha'
    return {'key': ' '.join(secret[i:i + 4] for i in range(0, len(secret), 4)),
            'qr': segno.make(link, error='m').svg_data_uri(scale=5, border=4, light='#fff')}


def admin_key(user):
    return AdminKey.objects.filter(user=user).first()


def is_admin(request):
    """An admin who has also passed the second step and has been active recently."""
    if not request.user.is_authenticated or not request.user.is_staff or not request.session.get('code_ok'):
        return False
    now, seen = int(time.time()), request.session.get('seen', 0)
    if now - seen > ADMIN_IDLE:
        return False
    if now - seen > 60:
        request.session['seen'] = now
    return True


# ---------- headers ----------
def content_policy(nonce=''):
    """Only the site's own scripts run, so text that slipped through as markup could not run code."""
    scripts = f"'nonce-{nonce}'" if nonce else "'none'"
    return (f"default-src 'none'; script-src {scripts}; style-src 'unsafe-inline'; img-src 'self' data: blob:; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


def headers(get_response):
    def middleware(request):
        response = get_response(request)
        response.headers.setdefault('Content-Security-Policy', content_policy())
        response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=()')
        if request.path.startswith('/api/'):
            response.headers.setdefault('Cache-Control', 'private, no-store')  # shared computers keep no copy
        return response
    return middleware
