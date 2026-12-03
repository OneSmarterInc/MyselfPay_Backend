from django.conf import settings
from django.db import migrations


def install(apps, schema_editor):
    import core
    with core.connect(settings.DOMAIN_DATABASE) as db:
        cursor = db.execute('SELECT * FROM myselfpay_main_data LIMIT 0')
        columns = {column[0] for column in cursor.description}
        if 'scraper_date' not in columns:
            db.execute('ALTER TABLE myselfpay_main_data ADD COLUMN scraper_date TEXT')


class Migration(migrations.Migration):
    atomic = False
    dependencies = [('api', '0024_myselfpay_main_data')]
    operations = [migrations.RunPython(install, reverse_code=migrations.RunPython.noop)]
