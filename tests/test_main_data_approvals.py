import csv,json,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import core,main_data,center_profile,center_contact
ROOT=Path(main_data.__file__).resolve().parent
class ApprovalTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.path=str(Path(self.temp.name)/'test.sqlite3');core.initialize(self.path)
  with core.connect(self.path) as db:
   db.executescript((ROOT/'ops/myselfpay-main-data.sql').read_text(encoding='utf-8-sig'))
   db.executescript((core.ROOT/'ops/center-profile.sql').read_text())
  csvpath=Path(self.temp.name)/'input.csv'
  with csvpath.open('w',newline='',encoding='utf-8') as f:
   wr=csv.writer(f);wr.writerow(main_data.FIELDS);wr.writerow(['Synthetic Main Data Center','Ohio OH','null','null','null','owner@example.com','null','MRI starts at $600\nCT starts at $300'])
  main_data.run(csvpath,self.path,apply=True,publish_rows=True)
  with core.connect(self.path) as db:self.key=db.execute('SELECT entry_key FROM myselfpay_main_data').fetchone()['entry_key']
  self.audit=patch('audit.log');self.audit.start()
 def tearDown(self):self.audit.stop();self.temp.cleanup()
 def add(self,field,value,status='pending'):
  ident='edit-'+field+str(time.time_ns());now=time.time()
  with core.connect(self.path) as db:db.execute('INSERT INTO center_profile_edits(id,entry_key,email_hash,field,value,submitted,status,decided) VALUES(?,?,?,?,?,?,?,?)',(ident,self.key,'test',field,value,now,status,now if status=='approved' else None))
  return ident
 def row(self):
  with core.connect(self.path) as db:return dict(db.execute('SELECT * FROM myselfpay_main_data').fetchone())
 def published(self):
  with core.connect(self.path) as db:return json.loads(db.execute('SELECT payload FROM entries WHERE batch_id=? AND entry_key=?',(core.active_batch(db),self.key)).fetchone()['payload'])
 def test_pending_is_not_applied_then_approval_updates_every_projection(self):
  ident=self.add('address','123 Main Street, Cincinnati, OH 45202')
  self.assertIsNone(self.row()['center_address'])
  result=center_profile.approve(self.path,ident,'Reviewer')
  row=self.row();self.assertEqual(row['center_address'],'123 Main Street, Cincinnati, OH 45202');self.assertEqual(row['center_zip'],'45202')
  payload=self.published();self.assertEqual(payload['address'],row['center_address']);self.assertEqual(payload['main_data_values']['center_address'],row['center_address'])
  self.assertEqual(payload['main_data_values']['center_zip'],'45202');self.assertEqual(payload['main_data_values']['center_price'],'MRI starts at $600\nCT starts at $300')
  with core.connect(self.path) as db:self.assertEqual(core.active_batch(db),result['batch'])
 def test_website_zip_state_are_saved_to_main_table(self):
  for field,value,col,expected in [('website','https://example.com','center_website','https://example.com'),('zip','45202','center_zip','45202'),('state','CA','center_state','California CA')]:
   center_profile.approve(self.path,self.add(field,value),'Reviewer');self.assertEqual(self.row()[col],expected);self.assertEqual(self.published()['main_data_values'][col],expected)
  self.assertEqual(self.published()['website'],'https://example.com')
 def test_verified_phone_and_default_email_sync(self):
  for field,value,col in [('phone','+12125550123','center_phone_no'),('email','new@example.com','center_email')]:
   with core.connect(self.path) as db:
    payload=self.published();payload[field]=value
    center_contact._clone_batch(db,'verified-'+field,{self.key:payload},{'center_contact':field})
   self.assertEqual(self.row()[col],value);self.assertEqual(self.published()['main_data_values'][col],value)
 def test_failed_publication_rolls_back_main_row_and_pending_status(self):
  ident=self.add('website','https://example.com');before=self.published()
  with patch('spatial.clone_index',side_effect=RuntimeError('index failed')):
   with self.assertRaises(RuntimeError):center_profile.approve(self.path,ident,'Reviewer')
  self.assertIsNone(self.row()['center_website']);self.assertEqual(self.published(),before)
  with core.connect(self.path) as db:self.assertEqual(db.execute('SELECT status FROM center_profile_edits WHERE id=?',(ident,)).fetchone()['status'],'pending')
 def test_reconcile_only_approved_changes_and_repeat_is_noop(self):
  self.add('website','https://example.com',status='approved');self.add('address','999 Pending Road',status='pending')
  self.assertEqual(main_data.reconcile_approved_profiles(self.path)['affected_centers'],1);self.assertIsNone(self.row()['center_website'])
  done=main_data.reconcile_approved_profiles(self.path,apply=True);self.assertEqual(done['affected_centers'],1)
  self.assertEqual(self.row()['center_website'],'https://example.com');self.assertIsNone(self.row()['center_address'])
  self.assertEqual(main_data.reconcile_approved_profiles(self.path,apply=True)['affected_centers'],0)
if __name__=='__main__':unittest.main(verbosity=2)
