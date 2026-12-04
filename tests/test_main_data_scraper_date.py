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

    def test_new_row_cannot_steal_later_existing_center_key(self):
        main_data.run(self.write('12/01/2026'),self.path,apply=True,publish_rows=True)
        with core.connect(self.path) as db:
            owner=dict(db.execute('SELECT * FROM myselfpay_main_data').fetchone())
            # Force the unmatched row before the owner, reproducing the AWS failure.
            db.execute('UPDATE myselfpay_main_data SET record_key=? WHERE record_key=?',('z-owner',owner['record_key']))
            db.execute('INSERT INTO myselfpay_main_data(record_key,center_name,center_state,center_zip,center_email,center_price) VALUES(?,?,?,?,?,?)',('a-new',owner['center_name'],owner['center_state'],'45203',owner['center_email'],'MRI starts at $500'))
            result=main_data.publish(db)
        self.assertEqual(result['published_centers'],2)
        with core.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT entry_key FROM myselfpay_main_data WHERE record_key=?',('z-owner',)).fetchone()['entry_key'],owner['entry_key'])
            self.assertEqual(db.execute('SELECT entry_key FROM myselfpay_main_data WHERE record_key=?',('a-new',)).fetchone()['entry_key'],'main-a-new')
            self.assertEqual(main_data.publish(db)['published_centers'],2)

    def test_hidden_owner_keeps_key_reserved(self):
        main_data.run(self.write(),self.path,apply=True,publish_rows=True)
        with core.connect(self.path) as db:
            owner=dict(db.execute('SELECT * FROM myselfpay_main_data').fetchone())
            db.execute('UPDATE myselfpay_main_data SET center_email=NULL,center_price=NULL')
            db.execute('INSERT INTO myselfpay_main_data(record_key,center_name,center_state,center_zip,center_email) VALUES(?,?,?,?,?)',('new-hidden-owner',owner['center_name'],owner['center_state'],owner['center_zip'],'new@example.test'))
            result=main_data.publish(db)
        self.assertEqual(result['published_centers'],1)
        with core.connect(self.path) as db:self.assertEqual(db.execute('SELECT entry_key FROM myselfpay_main_data WHERE record_key=?',('new-hidden-owner',)).fetchone()['entry_key'],'main-new-hidden-owner')

    def test_preserve_missing_keeps_email_and_updates_new_prices(self):
        path=self.write('12/01/2026')
        main_data.run(path,self.path,apply=True,publish_rows=True)
        with path.open(encoding='utf-8',newline='') as f:rows=list(csv.reader(f))
        rows[1][5]='null';rows[1][7]='MRI starts at $450'
        with path.open('w',encoding='utf-8',newline='') as f:csv.writer(f).writerows(rows)
        main_data.run(path,self.path,apply=True,publish_rows=True,preserve_missing=True,backup_dir=Path(self.temp.name)/'backups')
        with core.connect(self.path) as db:
            row=dict(db.execute('SELECT * FROM myselfpay_main_data').fetchone())
            self.assertEqual(row['center_email'],'owner@example.test')
            self.assertEqual(row['center_price'],'MRI starts at $450')
        # Default replacement mode still permits an explicit field removal.
        main_data.run(path,self.path,apply=True,backup_dir=Path(self.temp.name)/'backups')
        with core.connect(self.path) as db:self.assertIsNone(db.execute('SELECT center_email FROM myselfpay_main_data').fetchone()['center_email'])
