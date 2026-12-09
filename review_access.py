"""Explicitly enabled, expiring App Review access for fictional test identities only."""
import hashlib
import hmac
import os
import re
import time

PHONES = frozenset({'+12025550147', '+12025550148', '+12025550149'})
PREFIX = 'app-review:'

def configuration(phone, owner):
    if phone not in PHONES or not owner.startswith(('mobile-auth:', 'forget:')):
        return None
    if os.environ.get('APP_REVIEW_ENABLED') != '1':
        return None
    digest = os.environ.get('APP_REVIEW_CODE_SHA256', '')
    try:
        expires = float(os.environ.get('APP_REVIEW_EXPIRES', '0'))
    except ValueError:
        return None
    if not re.fullmatch(r'[a-f0-9]{64}', digest) or not time.time() < expires <= time.time() + 60 * 86400:
        return None
    return digest

def approve(phone, owner, provider, code):
    digest = configuration(phone, owner)
    return bool(digest and hmac.compare_digest(provider, PREFIX + digest)
                and hmac.compare_digest(hashlib.sha256(code.encode()).hexdigest(), digest))
