"""Retired adapter: no external Secure Mail requests are permitted."""
from urllib.request import HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Secure Mail integration has been removed')

def request(path, data=None, idempotency_key=None):
    raise RuntimeError('Secure Mail integration has been removed')

def send_message(message, recipient):
    raise RuntimeError('Secure Mail integration has been removed')
