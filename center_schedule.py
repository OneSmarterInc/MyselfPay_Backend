"""Working-hour preferences shared by public booking and center scheduling."""
from datetime import datetime, time

PERIODS={'morning':(time(0),time(12)),'afternoon':(time(12),time(23,59,59))}

def saved(entry_key):
    from django.apps import apps
    if not apps.ready:return None
    from center_pro.models import Center,WorkingHours
    center=Center.objects.filter(directory_key=entry_key,directory_active=True).first()
    if not center:return None
    hours=list(WorkingHours.objects.filter(center=center).values('weekday','opens','closes','closed'))
    if not hours:return None
    return {'timezone':center.timezone,'working_hours':[{**row,'opens':row['opens'].strftime('%H:%M'),'closes':row['closes'].strftime('%H:%M')} for row in hours]}

def bounds(hours,day,period):
    row=next((row for row in hours if row['weekday']==day.weekday()),None)
    if not row or row['closed']:return None
    begin,end=PERIODS[period]
    begin=max(begin,time.fromisoformat(row['opens']));end=min(end,time.fromisoformat(row['closes']))
    return (begin,end) if begin<end else None
