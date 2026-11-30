"""Paginated center history from existing workspace and portal records."""
from datetime import datetime, timezone, date, timedelta, time
from zoneinfo import ZoneInfo
from rest_framework.exceptions import ValidationError
from django.db import connection
from django.contrib.auth import get_user_model
from .integration import DomainConnection


class CenterActivityRows:
    def __init__(self, center, date_from="", date_to=""):
        self.center=center
        self.db=DomainConnection()
        epoch="(julianday(created_at)-2440587.5)*86400.0" if connection.vendor=='sqlite' else 'EXTRACT(EPOCH FROM created_at)::double precision'
        user_table=connection.ops.quote_name(get_user_model()._meta.db_table)
        parts=[f"SELECT 'event-' || CAST(a.id AS TEXT) AS id,a.action,a.reference,{epoch.replace('created_at','a.created_at')} AS happened,CASE WHEN a.action='access.directory_owner' THEN 'System' WHEN u.is_superuser THEN 'Administrator' ELSE 'Center team' END AS performed_by,'' AS field,'' AS old_value,'' AS new_value FROM center_pro_auditevent a LEFT JOIN {user_table} u ON u.id=a.actor_id WHERE a.center_id=?"]
        self.params=[center.pk]
        if center.directory_key:
            key=center.directory_key
            parts.extend([
                "SELECT 'profile-submit-' || id,'profile.submitted','PROFILE-' || id,submitted,'Center team',field,COALESCE(old_value,''),value FROM center_profile_edits WHERE entry_key=?",
                "SELECT 'profile-decision-' || id,'profile.' || status,'PROFILE-' || id,decided,'Administrator',field,COALESCE(old_value,''),value FROM center_profile_edits WHERE entry_key=? AND status IN ('approved','rejected') AND decided IS NOT NULL",
                "SELECT 'price-submit-' || id,'price.submitted','PRICE-' || id,submitted,'Center team',exam,'',CAST(amount_cents AS TEXT) FROM center_price_submissions WHERE entry_key=?",
                "SELECT 'price-decision-' || id,'price.' || status,'PRICE-' || id,decided,'Administrator',exam,'',CAST(amount_cents AS TEXT) FROM center_price_submissions WHERE entry_key=? AND status IN ('approved','rejected') AND decided IS NOT NULL",
            ])
            self.params.extend([key]*4)
            contains="EXISTS (SELECT 1 FROM json_each(entry_keys) WHERE value=?)" if connection.vendor=='sqlite' else 'jsonb_exists(entry_keys::jsonb,?)'
            parts.append("SELECT 'contact-' || id,'contact.updated','CONTACT-' || id,changed,'Center team',field,old_value,new_value FROM center_contact_changes WHERE "+contains)
            self.params.append(key)
        self.sql=' UNION ALL '.join(parts)
        limits=[]
        try:
            start=date.fromisoformat(date_from) if date_from else None
            end=date.fromisoformat(date_to) if date_to else None
            if start and end and start>end:raise ValueError()
            zone=ZoneInfo(center.timezone)
            if start:
                limits.append('happened>=?');self.params.append(datetime.combine(start,time.min,zone).timestamp())
            if end:
                limits.append('happened<?');self.params.append(datetime.combine(end+timedelta(days=1),time.min,zone).timestamp())
        except (ValueError,OverflowError):raise ValidationError('Enter a valid date range. From date must be on or before To date.') from None
        if limits:self.sql='SELECT * FROM ('+self.sql+') AS dated_activity WHERE '+' AND '.join(limits)

    def count(self):
        return self.db.execute('SELECT COUNT(*) AS n FROM ('+self.sql+') AS activity',self.params).fetchone()['n']
    def __getitem__(self, page):
        start=page.start or 0
        rows=self.db.execute('SELECT * FROM ('+self.sql+') AS activity ORDER BY happened DESC,id DESC LIMIT ? OFFSET ?',(*self.params,page.stop-start,start)).fetchall()
        from .models import AuditEvent,Membership
        event_ids=[int(row['id'][6:]) for row in rows if row['id'].startswith('event-')]
        events={event.pk:event for event in AuditEvent.objects.filter(center=self.center,pk__in=event_ids).select_related('actor')}
        member_ids=[int(row['reference'][7:]) for row in rows if row['action'].startswith('access.') and row['reference'].startswith('MEMBER-') and row['reference'][7:].isdigit()]
        members={member.pk:member for member in Membership.objects.filter(center=self.center,pk__in=member_ids).select_related('user')}
        result=[]
        for row in rows:
            item={**row,'created_at':datetime.fromtimestamp(float(row['happened']),timezone.utc).isoformat(),'subject_name':'','subject_email':'','actor_email':'','reason':''}
            if row['id'].startswith('event-'):
                event=events[int(row['id'][6:])];details=event.details or {}
                if event.action!='access.directory_owner':
                    item['performed_by']=event.actor.get_full_name() or event.actor.email or event.actor.username
                    item['actor_email']=event.actor.email
                item['reason']=details.get('reason','')
                item.update(subject_name=details.get('name',''),subject_email=details.get('email',''),field=details.get('field',item['field']),old_value=details.get('old_value',item['old_value']),new_value=details.get('new_value',item['new_value']))
                if row['action'].startswith('access.') and not item['subject_email']:
                    member=members.get(int(row['reference'][7:])) if row['reference'].startswith('MEMBER-') and row['reference'][7:].isdigit() else None
                    if member:item.update(subject_name=member.user.get_full_name() or member.user.username,subject_email=member.user.email)
                    else:item['subject_name']='Staff identity not recorded in this older log'
                if row['action'].startswith('access.'):item['field']='access'
            result.append(item)
        return result
