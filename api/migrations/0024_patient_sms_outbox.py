from django.conf import settings
from django.db import migrations

def create_schema(apps,schema_editor):
 import patient_sms
 patient_sms.initialize(settings.DOMAIN_DATABASE)

class Migration(migrations.Migration):
 atomic=False
 dependencies=[('api','0023_center_request_inboxes')]
 operations=[migrations.RunPython(create_schema,reverse_code=migrations.RunPython.noop)]
