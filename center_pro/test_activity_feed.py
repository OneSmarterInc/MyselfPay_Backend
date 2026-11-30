import json,time
from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APIRequestFactory,force_authenticate
from .models import Center,Membership,AuditEvent
from .integration import DomainConnection
from .views import AuditView

class CenterActivityFeedTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username='history-owner')
        self.center=Center.objects.create(name='History center',directory_key='history-center')
        Membership.objects.create(user=self.user,center=self.center,role='owner')
        db=DomainConnection();now=time.time()
        from pathlib import Path
        for name in ('center-profile.sql','center-prices.sql','center-contact.sql'):
            for sql in (Path(__file__).resolve().parents[1]/'ops'/name).read_text().split(';'):
                if sql.strip():db.execute(sql)
        for key in ('history-center','unrelated-center'):
            db.execute('INSERT INTO center_profile_edits(id,entry_key,email_hash,field,value,old_value,submitted,status,decided,decided_by) VALUES(?,?,?,?,?,?,?,?,?,?)',(key,key,'synthetic','zip','44122','45123',now-30,'approved',now-20,'admin'))
            db.execute('INSERT INTO center_price_submissions(id,entry_key,email_hash,exam,amount_cents,price_type,contrast,interpretation_included,submitted,status,decided) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(key,key,'synthetic','MRI',40000,'fixed','without','yes',now-15,'rejected',now-10))
            db.execute('INSERT INTO center_contact_changes VALUES(?,?,?,?,?,?,?,?)',(key,'phone','111','222',json.dumps([key]),'new','old',now-5))
        AuditEvent.objects.create(center=self.center,actor=self.user,action='access.directory_owner',reference='MEMBER-1')
    def fetch(self,page=1,user=None,**params):
        request=APIRequestFactory().get('/audit',{'page':page,**params},HTTP_HOST='localhost');force_authenticate(request,user=user or self.user)
        return AuditView.as_view()(request,center_id=self.center.pk)
    def test_profile_decisions_prices_contacts_and_access_share_newest_first_timeline(self):
        response=self.fetch();self.assertEqual(response.status_code,200)
        self.assertEqual(response.data['count'],6)
        rows=response.data['results']
        self.assertEqual([r['action'] for r in rows],['access.directory_owner','contact.updated','price.rejected','price.submitted','profile.approved','profile.submitted'])
        self.assertEqual(len({r['id'] for r in rows}),6)
        self.assertFalse(any('unrelated-center' in r['reference'] for r in rows))
        approved=next(r for r in rows if r['action']=='profile.approved')
        self.assertEqual((approved['old_value'],approved['new_value']),('45123','44122'))
        self.assertEqual(approved['performed_by'],'Administrator')
        self.assertEqual(rows[0]['performed_by'],'System')
    def test_unassigned_user_cannot_read_another_centers_history(self):
        other=get_user_model().objects.create_user(username='unassigned')
        self.assertEqual(self.fetch(user=other).status_code,404)
    def test_unmapped_center_keeps_its_workspace_activity(self):
        self.center.directory_key=None;self.center.save(update_fields=['directory_key'])
        response=self.fetch()
        self.assertEqual(response.data['count'],1)
        self.assertEqual(response.data['results'][0]['reference'],'MEMBER-1')

    def test_default_page_size_is_ten(self):
        for i in range(12):AuditEvent.objects.create(center=self.center,actor=self.user,action='schedule.slot_added',reference=f'SLOT-{i}')
        first=self.fetch();second=self.fetch(2)
        self.assertEqual(first.data['count'],18)
        self.assertEqual(len(first.data['results']),10);self.assertEqual(len(second.data['results']),8)

    def test_date_filter_includes_full_center_local_day(self):
        from datetime import datetime,timezone
        self.center.directory_key=None;self.center.save(update_fields=['directory_key'])
        AuditEvent.objects.filter(center=self.center).delete()
        for label,stamp in [('before','2026-11-30T04:59:59+00:00'),('start','2026-11-30T05:00:00+00:00'),('end','2026-12-01T04:59:59+00:00'),('after','2026-12-01T05:00:00+00:00')]:
            event=AuditEvent.objects.create(center=self.center,actor=self.user,action='schedule.slot_added',reference=label)
            AuditEvent.objects.filter(pk=event.pk).update(created_at=datetime.fromisoformat(stamp))
        response=self.fetch(date_from='2026-11-30',date_to='2026-11-30')
        self.assertEqual(response.status_code,200,response.data)
        self.assertEqual({row['reference'] for row in response.data['results']},{'start','end'})
        self.assertEqual(self.fetch(date_from='bad').status_code,400)
        self.assertEqual(self.fetch(date_from='2026-12-01',date_to='2026-11-30').status_code,400)

    def test_removed_staff_identity_and_actor_are_retained(self):
        from .access import assign_staff,revoke_staff
        self.user.first_name='Owner';self.user.email='owner@example.test';self.user.save()
        staff=assign_staff(self.user,self.center.pk,{'name':'Staff person','email':'staff@example.test'})
        revoke_staff(self.user,self.center.pk,staff.pk)
        rows=[row for row in self.fetch().data['results'] if row['action'] in ('access.assigned','access.revoked')]
        self.assertEqual(len(rows),2)
        for row in rows:
            self.assertEqual(row['subject_name'],'Staff person');self.assertEqual(row['subject_email'],'staff@example.test')
            self.assertEqual(row['performed_by'],'Owner');self.assertEqual(row['actor_email'],'owner@example.test')
        removed=next(row for row in rows if row['action']=='access.revoked')
        self.assertEqual(removed['old_value'],'staff access');self.assertEqual(removed['new_value'],'Access removed')
