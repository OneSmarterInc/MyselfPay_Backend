"""Validated center-entered exam names shared by API and domain submissions."""
import re
import booking

def clean_exam(value):
    name=' '.join(str(value or '').split())
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ()/&+.,'-]{0,79}",name):
        raise booking.BookingError('Enter an exam name up to 80 characters, using letters, numbers, spaces or standard punctuation.')
    aliases={'mri':'MRI','ct':'CT','ultrasound':'Ultrasound','x-ray':'X-ray','x ray':'X-ray','dexa':'DEXA','pet/ct':'PET/CT','mammogram':'Mammogram'}
    return aliases.get(name.casefold(),name)
