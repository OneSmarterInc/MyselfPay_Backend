"""Order directory matches by ZIP number, not geographic distance."""
import re


def search_zip(value):
    match=re.fullmatch(r'\s*(\d{5})(?:-\d{4})?(?:\s*,\s*[A-Za-z ]+)?\s*',str(value or ''))
    return match[1] if match else ''


def center_zips(item):
    entry=item.get('entry',item)
    locations=item.get('locations') or entry.get('locations') or []
    values=[loc.get(key) for loc in locations for key in ('zip','zip_code','postal_code')]
    values += [entry.get(key) for key in ('zip','zip_code','postal_code','zip_codes')]
    values.append((entry.get('main_data_values') or {}).get('center_zip'))
    codes={match for value in values for match in re.findall(r'(?<!\d)(\d{5})(?:-\d{4})?(?!\d)',str(value or ''))}
    for value in (entry.get('address'),entry.get('coverage'),item.get('region')):
        codes.update(re.findall(r'\b[A-Z]{2}\s+(\d{5})(?:-\d{4})?\b',str(value or '')))
    return codes


def zip_rank(item,zip_code):
    target=int(zip_code)
    return min((abs(int(code)-target)*2-(int(code)>target) for code in center_zips(item)),default=float('inf'))


def order_zip_matches(items,zip_code):
    return sorted((item for item in items if center_zips(item)),key=lambda item:zip_rank(item,zip_code))
