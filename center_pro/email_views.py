"""Owner-managed verified mailboxes; only the default grants directory ownership."""
import hashlib
import json
import secrets
import time
from datetime import timedelta
from email.message import EmailMessage
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password, check_password
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from .models import Center, Membership, CenterEmail, CenterEmailCheck, AuditEvent, CenterLoginOTP
from .owner_views import OwnerView
from .integration import DomainConnection


def digest(value): return hashlib.sha256(value.encode()).hexdigest()

def entry(center):
    import core
    from directory_policy import visible_sql
    db=DomainConnection();predicate,values=visible_sql()
    row=db.execute('SELECT payload FROM entries WHERE batch_id=? AND entry_key=? AND '+predicate,(core.active_batch(db),center.directory_key,*values)).fetchone()
    if not row: raise ValidationError('This center has no active directory listing.')
    return json.loads(row['payload'])

def seed(center):
    if not CenterEmail.objects.filter(center=center,is_default=True).exists():
        address=str(entry(center).get('email','')).strip().lower()
        if address:
            CenterEmail.objects.update_or_create(center=center,address=address,defaults={'is_default':True,'verified_at':timezone.now()})

def records(center):
    return [{'id':row.pk,'email':row.address,'is_default':row.is_default,'verified':True} for row in CenterEmail.objects.filter(center=center).order_by('-is_default','address')]


def publish_default(center, address):
    """Update the published contact and outstanding request routing in one DB transaction."""
    import core, booking, center_contact
    db=DomainConnection();payload=entry(center);old=str(payload.get('email','')).strip().lower()
    payload.update(email=address,default_email_managed=True,appointment_email_approved=True)
    center_contact._clone_batch(db,'default-email-'+secrets.token_hex(8),{center.directory_key:payload},{'center_default_email':center.directory_key})
    # Existing requests follow this center's default, including old clinic OTP sessions.
    rows=db.execute('SELECT b.id,b.payload FROM booking_requests b JOIN center_request_routes r ON r.request_id=b.id WHERE r.clinic_id=?',(center.directory_key,)).fetchall()
    for row in rows:
        value=booking.cipher().decrypt(row['payload'].encode()).decode()
        value=json.loads(value)
        if value.get('clinic_id')!=center.directory_key:continue
        value.update(recipient=address,inbox='')
        db.execute('UPDATE booking_requests SET payload=?,otp_hash=NULL,otp_expires=NULL,otp_sent=NULL,clinic_session_hash=NULL,clinic_session_expires=NULL WHERE id=?',(booking.pack(value),row['id']))
        db.execute('UPDATE center_request_routes SET email_hash=? WHERE request_id=? AND clinic_id=?',(booking.digest(address),row['id'],center.directory_key))
    if old and old!=address:
        db.execute('INSERT INTO center_email_history VALUES(?,?,?,?)',(booking.digest(address),booking.digest(old),booking.cipher().encrypt(old.encode()).decode(),time.time()))
    return old


def activate(center, target, actor):
    old=CenterEmail.objects.filter(center=center,is_default=True).first()
    if old and old.pk==target.pk:return False
    users=get_user_model().objects.filter(email__iexact=target.address)
    if users.count()>1:raise ValidationError('Multiple accounts use this email. Contact support.')
    user=users.first()
    if user and not user.is_active:raise ValidationError('This email account is inactive. Contact support.')
    if not user:
        user=get_user_model().objects.create_user(username='center-'+secrets.token_hex(12),email=target.address)
        user.set_unusable_password();user.save(update_fields=['password'])
    publish_default(center,target.address)
    CenterEmail.objects.filter(center=center,is_default=True).update(is_default=False)
    target.is_default=True;target.save(update_fields=['is_default'])
    # Do not change separately assigned staff or access to any other center.
    managed=list(CenterEmail.objects.filter(center=center).exclude(pk=target.pk).values_list('address',flat=True))
    managed_query=Q(pk__in=[])
    for address in managed:managed_query |= Q(user__email__iexact=address)
    revoked=Membership.objects.filter(managed_query,center=center,role='owner')
    user_ids=list(revoked.values_list('user_id',flat=True));revoked.delete()
    CenterLoginOTP.objects.filter(user_id__in=user_ids,used_at__isnull=True).update(used_at=timezone.now())
    membership,_=Membership.objects.get_or_create(center=center,user=user,defaults={'role':'owner'})
    if membership.role!='owner':membership.role='owner';membership.save(update_fields=['role'])
    AuditEvent.objects.create(center=center,actor=actor,action='center.email.default_changed',reference=f'EMAIL-{target.pk}',details={'email':target.address,'old_value':old.address if old else '', 'new_value':target.address,'field':'email'})
    return actor.pk!=user.pk


class EmailInput(serializers.Serializer):
    action=serializers.ChoiceField(choices=['add','change','default'])
    email=serializers.EmailField(required=False,max_length=254)
    email_id=serializers.IntegerField(required=False,min_value=1)

class CenterEmailsView(OwnerView):
    @transaction.atomic
    def get(self,request,center_id):
        member=self.owner(request,center_id)
        center=Center.objects.select_for_update().get(pk=member.center_id)
        seed(center)
        return Response({'emails':records(center)})

    @transaction.atomic
    def delete(self,request,center_id):
        member=self.owner(request,center_id)
        center=Center.objects.select_for_update().get(pk=member.center_id)
        get_object_or_404(Membership,center=center,user=request.user,role='owner')
        field=serializers.IntegerField(min_value=1)
        email_id=field.run_validation(request.data.get('email_id'))
        target=get_object_or_404(CenterEmail,center=center,pk=email_id)
        if target.is_default:raise ValidationError('Set another email as default before deleting this email.')
        # Pending codes for the deleted address cannot recreate or activate it.
        CenterEmailCheck.objects.filter(center=center,used_at__isnull=True).filter(Q(address__iexact=target.address)|Q(replace_id=target.pk)).update(used_at=timezone.now())
        AuditEvent.objects.create(center=center,actor=request.user,action='center.email.deleted',reference=f'EMAIL-{target.pk}',details={'email':target.address,'field':'email','old_value':target.address,'new_value':'Email removed'})
        target.delete()
        return Response({'emails':records(center),'detail':'Email removed.'})

    def post(self,request,center_id):
        member=self.owner(request,center_id)
        form=EmailInput(data=request.data);form.is_valid(raise_exception=True)
        data=form.validated_data;now=timezone.now()
        with transaction.atomic():
            center=Center.objects.select_for_update().get(pk=member.center_id)
            # Recheck ownership after acquiring the same lock used for default switches.
            get_object_or_404(Membership,center=center,user=request.user,role='owner')
            seed(center)
            target=None
            if data['action']!='add':target=get_object_or_404(CenterEmail,center=center,pk=data.get('email_id'))
            address=target.address if data['action']=='default' else str(data.get('email','')).strip().lower()
            if not address:raise ValidationError({'email':'Enter an email address.'})
            if data['action']!='default' and CenterEmail.objects.filter(center=center,address=address).exists():raise ValidationError('This email is already saved.')
            if data['action']=='add' and CenterEmail.objects.filter(center=center).count()>=12:raise ValidationError('A center can save up to 12 email addresses.')
            if target and data['action']=='default' and target.is_default:raise ValidationError('This is already the active default email.')
            if CenterEmailCheck.objects.filter(center=center,actor=request.user,created_at__gt=now-timedelta(hours=1)).count()>=5:raise ValidationError('Too many code requests. Try again in an hour.')
            challenge=secrets.token_urlsafe(32);code=f'{secrets.randbelow(1000000):06d}'
            CenterEmailCheck.objects.filter(center=center,actor=request.user,used_at__isnull=True).update(used_at=now)
            check=CenterEmailCheck.objects.create(center=center,actor=request.user,challenge_digest=digest(challenge),code_digest=make_password(code),address=address,action=data['action'],replace_id=target.pk if target else None,expires_at=now+timedelta(minutes=10))
        import booking_mail
        message=EmailMessage();message['Subject']='Verify your MySelfPay center email'
        message.set_content('Your MySelfPay center email verification code is: '+code+'\n\nEnter this code in Center profiles. It expires in 10 minutes and can be used once. Do not share it.')
        message.add_alternative(booking_mail.otp_html(code,label='CENTER EMAIL',title='Verify your center email',instructions='Enter this code in Center profiles to confirm the email change.',note='Only the active default email is used for center owner login and appointment requests.'),subtype='html')
        try:booking_mail.send_message(message,address,smtp_only=True)
        except booking_mail.MailDeliveryUncertain:
            return Response({'challenge':challenge,'sent_to':address,'detail':'Sending could not be confirmed. Enter the code if it arrives.'})
        except booking_mail.MailUnavailable as error:
            check.used_at=timezone.now();check.save(update_fields=['used_at'])
            return Response({'detail':str(error)},status=503)
        return Response({'challenge':challenge,'sent_to':address,'expires_in':600})

class CenterEmailVerifyView(OwnerView):
    def post(self,request,center_id):
        self.owner(request,center_id)
        challenge=str(request.data.get('challenge',''))[:256];code=str(request.data.get('code',''))[:12]
        with transaction.atomic():
            center=Center.objects.select_for_update().get(pk=center_id)
            get_object_or_404(Membership,center=center,user=request.user,role='owner')
            check=CenterEmailCheck.objects.select_for_update().filter(center=center,actor=request.user,challenge_digest=digest(challenge),used_at__isnull=True,expires_at__gt=timezone.now(),attempts__lt=5).first()
            if not check:return Response({'detail':'Code expired or already used. Request a new code.'},status=400)
            check.attempts+=1
            if len(code)!=6 or not code.isascii() or not code.isdigit() or not check_password(code,check.code_digest):
                check.save(update_fields=['attempts']);return Response({'detail':'Incorrect code. Please try again.'},status=400)
            login_required=False
            if check.action=='add':
                target,created=CenterEmail.objects.get_or_create(center=center,address=check.address,defaults={'verified_at':timezone.now()})
                if not created:raise ValidationError('This email is already saved.')
            elif check.action=='change':
                old=get_object_or_404(CenterEmail,center=center,pk=check.replace_id)
                if CenterEmail.objects.filter(center=center,address=check.address).exists():raise ValidationError('This email is already saved.')
                target=CenterEmail.objects.create(center=center,address=check.address,verified_at=timezone.now())
                if old.is_default:login_required=activate(center,target,request.user)
                old.delete()
            else:
                target=get_object_or_404(CenterEmail,center=center,pk=check.replace_id,address=check.address)
                login_required=activate(center,target,request.user)
            check.used_at=timezone.now();check.save(update_fields=['attempts','used_at'])
            AuditEvent.objects.create(center=center,actor=request.user,action='center.email.verified',reference=f'EMAIL-{target.pk}',details={'email':target.address,'new_value':target.address,'field':'email'})
            return Response({'emails':records(center),'login_required':login_required,'detail':'Default email updated. Sign in with the new default email.' if login_required else 'Center email saved.'})
