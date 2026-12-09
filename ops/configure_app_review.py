#!/usr/bin/env python3
"""Run locally on the AWS host as root; no secrets are accepted on the command line."""
import argparse
import getpass
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--disable', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'linux' or os.geteuid() != 0:
        raise SystemExit('Run this command with sudo on the Linux application server.')
    root = Path(__file__).resolve().parent.parent
    service = 'myselfpay-backend.service'
    pid = subprocess.check_output(['systemctl','show',service,'--property=MainPID','--value'],text=True).strip()
    if not pid.isdigit() or pid == '0':
        raise SystemExit('The production backend service must be running first.')
    # Reuse the exact running service configuration, including its canonical database.
    runtime = dict(value.decode().split('=',1) for value in Path('/proc',pid,'environ').read_bytes().split(b'\0') if b'=' in value)
    updates = {'APP_REVIEW_ENABLED':'0'}
    code = ''
    if not args.disable:
        code = getpass.getpass('Choose a six-digit App Review code (do not send it in chat): ')
        again = getpass.getpass('Repeat the App Review code: ')
        if code != again or not re.fullmatch(r'[0-9]{6}',code):
            raise SystemExit('Codes must match and contain exactly six digits; nothing was changed.')
        updates = {'APP_REVIEW_ENABLED':'1','APP_REVIEW_CODE_SHA256':hashlib.sha256(code.encode()).hexdigest(),'APP_REVIEW_EXPIRES':str(int(time.time()+30*86400))}
        setup_env = {**runtime,**updates,'APP_REVIEW_SETUP_CODE':code}
        subprocess.run([sys.executable,'manage.py','setup_app_review'],cwd=root,env=setup_env,check=True)
    else:
        # Revoke existing reviewer sessions as well as future fixed-code challenges.
        script = "import core,review_access; from django.conf import settings; db=core.connect(settings.DOMAIN_DATABASE); db.execute('DELETE FROM sessions WHERE member_id IN (SELECT member_id FROM mobile_accounts WHERE phone IN (?,?,?))',tuple(sorted(review_access.PHONES))); db.commit(); db.close()"
        subprocess.run([sys.executable,'manage.py','shell','-c',script],cwd=root,env=runtime,check=True)
    old_umask = os.umask(0o077)
    try:
        env_path = Path('/etc/myselfpay-app-review.env')
        env_path.write_text(''.join(key+'='+value+'\n' for key,value in updates.items()))
        env_path.chmod(0o600)
        dropin = Path('/etc/systemd/system/myselfpay-backend.service.d/99-app-review.conf')
        dropin.parent.mkdir(parents=True,exist_ok=True)
        dropin.write_text('[Service]\nEnvironmentFile=/etc/myselfpay-app-review.env\n')
    finally:
        os.umask(old_umask)
    subprocess.run(['systemctl','daemon-reload'],check=True)
    subprocess.run(['systemctl','restart',service],check=True)
    print('App Review access disabled and reviewer sessions revoked.' if args.disable else 'App Review access enabled for 30 days. Only fictional test numbers are eligible. The code was not printed or stored in plaintext.')

if __name__ == '__main__':
    main()
