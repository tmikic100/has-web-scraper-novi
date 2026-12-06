"""Minimal single-admin authentication for api.py's /admin/* endpoints --
no user table, no external auth service: just one password (hashed, kept in
an env var) and a signed, time-limited token the frontend holds between
requests.

Three environment variables must be set before the admin endpoints work:
  ADMIN_PASSWORD_SALT  -- a random hex string, fixed once
  ADMIN_PASSWORD_HASH  -- pbkdf2_hmac('sha256', password, salt, 100_000) as hex
  ADMIN_TOKEN_SECRET   -- a separate random hex string, signs issued tokens

Generate all three for a chosen password by running this file directly:
  python -m app.auth YourChosenPassword
This prints the env vars to set (e.g. in Railway) -- the plaintext password
itself is never written anywhere, only typed into your own terminal.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time

TOKEN_TTL_SECONDS = 7 * 24 * 3600  # a week


def _pbkdf2(password, salt_hex):
    return hashlib.pbkdf2_hmac(
        'sha256', password.encode(), bytes.fromhex(salt_hex), 100_000
    ).hex()


def verify_password(password):
    """Checks a login attempt's password against ADMIN_PASSWORD_SALT/HASH.
    Returns False (rather than raising) if those env vars aren't set at all,
    so a not-yet-configured deployment just can't log in instead of 500ing."""
    salt = os.environ.get('ADMIN_PASSWORD_SALT')
    expected = os.environ.get('ADMIN_PASSWORD_HASH')
    if not salt or not expected:
        return False
    return hmac.compare_digest(_pbkdf2(password, salt), expected)


def issue_token():
    """Builds a signed token good for TOKEN_TTL_SECONDS: a base64 JSON
    payload (just an expiry timestamp) plus an HMAC-SHA256 signature over
    that payload, joined with a dot -- a minimal hand-rolled JWT, since the
    one thing we need (tamper-evident expiry) doesn't need a whole library."""
    secret = os.environ['ADMIN_TOKEN_SECRET']
    payload = json.dumps({'exp': time.time() + TOKEN_TTL_SECONDS}).encode()
    payload_b64 = base64.urlsafe_b64encode(payload)
    sig = hmac.new(secret.encode(), payload_b64, hashlib.sha256).hexdigest()
    return f'{payload_b64.decode()}.{sig}'


def verify_token(token):
    """Returns True only if `token` was issued by issue_token() above (valid
    signature) and hasn't expired yet."""
    secret = os.environ.get('ADMIN_TOKEN_SECRET')
    if not secret or not token or '.' not in token:
        return False
    payload_b64, sig = token.rsplit('.', 1)
    expected_sig = hmac.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return False
    try:
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode()))
    except Exception:
        return False
    return payload.get('exp', 0) > time.time()


def generate_admin_credentials(password):
    salt = secrets.token_hex(16)
    pw_hash = _pbkdf2(password, salt)
    token_secret = secrets.token_hex(32)
    print(f'ADMIN_PASSWORD_SALT={salt}')
    print(f'ADMIN_PASSWORD_HASH={pw_hash}')
    print(f'ADMIN_TOKEN_SECRET={token_secret}')


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 2:
        print('Usage: python -m app.auth <new-admin-password>')
        print('Prints the env vars to set (e.g. in Railway); the password itself is not saved anywhere.')
    else:
        generate_admin_credentials(sys.argv[1])
