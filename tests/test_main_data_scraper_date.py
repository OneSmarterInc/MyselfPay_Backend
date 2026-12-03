import csv, importlib, json, tempfile, unittest
from pathlib import Path
import core, main_data

class ScraperDateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=str(Path(self.temp.name)/'test.sqlite3')
        core.initialize(self.path)
        with core.connect(self.path) as db:
            db.executescript((Path(main_data.__file__).parent/'ops/myselfpay-main-data.sql').read_text())
    def tearDown(self):self.temp.cleanup()
    def write(self,date=None):
        path=Path(self.temp.name)/'input.csv'
        with path.open('w',newline='',encoding='utf-8') as f:
            w=csv.writer(f);w.writerow(main_data.FIELDS+(('scraper_date',) if date is not None else ()))
            w.writerow(['Synthetic Center','Ohio OH','45202','null','null','owner@example.test','null','MRI starts at $600']+([date] if date is not None else []))
        return path
    def test_date_saved_published_and_legacy_import_preserves_it(self):
        path=self.write('12/01/2026')
        result=main_data.run(path,self.path,apply=True,publish_rows=True)
        with core.connect(self.path) as db:
            row=dict(db.execute('SELECT * FROM myselfpay_main_data').fetchone())
            payload=json.loads(db.execute('SELECT payload FROM entries WHERE batch_id=?',(result['batch'],)).fetchone()['payload'])
        self.assertEqual(row['scraper_date'],'12/01/2026')
        self.assertEqual(payload['main_data_values']['scraper_date'],'12/01/2026')
        self.assertEqual(main_data.run(path,self.path,apply=True,publish_rows=True)['changed_rows'],0)
        self.assertEqual(main_data.run(self.write(),self.path,apply=True,publish_rows=True)['changed_rows'],0)
        with core.connect(self.path) as db:self.assertEqual(db.execute('SELECT scraper_date FROM myselfpay_main_data').fetchone()['scraper_date'],'12/01/2026')
    def test_invalid_dates_rejected(self):
        for date in ('2026-12-01','12/32/2026','1/1/2026',''):
            with self.assertRaises(ValueError):main_data.read_csv(self.write(date))
    def test_migration_adds_column_to_existing_table_and_is_repeatable(self):
        from unittest.mock import patch
        module=importlib.import_module('api.migrations.0025_main_data_scraper_date')
        with core.connect(self.path) as db:db.execute('ALTER TABLE myselfpay_main_data DROP COLUMN scraper_date')
        from types import SimpleNamespace
        with patch.object(module,'settings',SimpleNamespace(DOMAIN_DATABASE=self.path)):
            module.install(None,None);module.install(None,None)
        with core.connect(self.path) as db:self.assertIn('scraper_date',{c[0] for c in db.execute('SELECT * FROM myselfpay_main_data LIMIT 0').description})
