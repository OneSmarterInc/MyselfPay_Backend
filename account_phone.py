"""Signed-in, purpose-bound verification for replacing an account mobile number."""
import time
import accounts, booking, booking_phone, core, mobile_accounts, phone_accounts


def current(db, member_id):
    row=db.execute('SELECT phone FROM mobile_accounts WHERE member_id=?',(member_id,)).fetchone()
    if not row: raise booking.BookingError('Account mobile number unavailable.',404)
    return row['phone']


def owner(member_id, old_phone):
    return 'change-mobile:'+member_id+':'+booking.digest(old_phone)


def available(db, member_id, phone):
    ident,_=phone_accounts.identity(db,phone)
    if ident and ident!=member_id: raise booking.BookingError('This mobile number is already registered.',409)


def issue(path, member_id, data, ip):
    phone=booking_phone.phone_number(data.get('phone'))
    accounts.throttle(path,'change-mobile',ip,member_id)
    with core.connect(path) as db:
        old=current(db,member_id)
        if old==phone: raise booking.BookingError('Enter a different mobile number.')
        available(db,member_id,phone)
    return booking_phone.request_code(path,owner(member_id,old),phone)


def replace(path, member_id, data):
    phone=booking_phone.phone_number(data.get('phone'))
    ident=data.get('verification_id','')
    with core.connect(path) as db:
        old=current(db,member_id)
        purpose=owner(member_id,old)
        available(db,member_id,phone)
        row=db.execute('SELECT phone_hash,attempts FROM booking_phone_checks WHERE id=? AND owner_hash=?',(ident,booking.digest(purpose))).fetchone()
        if not row or row['phone_hash']!=booking.digest(phone): raise booking.BookingError('Verify the new mobile number first.',403)
        if row['attempts']>=5: raise booking.BookingError('Too many incorrect codes. Request another code.',429)
    checked=booking_phone.verify_code(path,purpose,ident,data.get('code',''))
    with booking.connection(path,write=True) as db:
        db.execute("INSERT INTO settings(key,value) VALUES('account-registration-lock','1') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
        if current(db,member_id)!=old: raise booking.BookingError('Your mobile number changed. Start again.',409)
        available(db,member_id,phone)
        booking_phone.require_verified(db,booking.digest(purpose),ident,checked['verification_token'],phone)
        db.execute('UPDATE mobile_accounts SET phone=?,verified_at=? WHERE member_id=?',(phone,time.time(),member_id))
        db.execute('UPDATE user_accounts SET phone=? WHERE member_id=?',(phone,member_id))
        db.execute("UPDATE booking_phone_checks SET state='consumed',proof_hash=NULL WHERE owner_hash=?",(booking.digest(purpose),))
        db.execute('DELETE FROM guest_usage WHERE member_id=?',(member_id,))
        db.execute('DELETE FROM sessions WHERE member_id=?',(member_id,))
        result=accounts.new_session(db,member_id,'')
    import audit
    audit.log('account.mobile.changed',actor=booking.digest(member_id),actor_type='patient',target_type='account',target_id=member_id)
    return result
