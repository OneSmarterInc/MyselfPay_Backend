"""Verified center default email policy, without importing Django models outside the app."""
def default_for(entry_key):
    from django.apps import apps
    if not apps.ready:return None
    from center_pro.models import CenterEmail
    return CenterEmail.objects.filter(center__directory_key=entry_key,center__directory_active=True,is_default=True).values_list('address',flat=True).first()

def managed(listings):
    return any(item.get('default_email_managed') or default_for(item['id']) for item in listings)
