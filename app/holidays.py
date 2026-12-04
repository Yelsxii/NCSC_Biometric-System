"""Verified PH national non-working dates. No employee data leaves the host.

Coverage: 2025/2026 and announced 2027 holidays (Proclamation 1427).
2027 Eid dates and subsequent local/supplemental proclamations remain pending.
Special WORKING days are excluded.
Office calendar overrides retain precedence. Unlisted years are not guessed.
"""
VERIFIED_YEARS = {2025, 2026, 2027}
PROVISIONAL_YEARS = {2027}
SOURCES = {
    '2027': 'https://lawphil.net/executive/proc/proc2026/proc_1427_2026.html',
    '2025': 'https://pco.gov.ph/news_releases/pbbm-issues-proclamation-declaring-regular-holidays-special-non-working-days-for-2025/',
    '2026': 'https://pco.gov.ph/wp-content/uploads/2025/09/20250903-PROC-1006-FRM.pdf.pdf',
    '2025-fitr': 'https://pco.gov.ph/news_releases/pbbm-declares-april-1-a-regular-holiday-to-mark-eidl-fitr/',
    '2025-adha': 'https://pco.gov.ph/news_releases/pbbm-declares-june-6-regular-holiday-for-eidl-adha-observance/',
    '2025-election': 'https://pco.gov.ph/news_releases/proclamation-no-878-declaring-monday-12-may-2025-a-special-non-working-holiday-throughout-the-country/',
    '2026-fitr': 'https://pco.gov.ph/news_releases/palace-declares-march-20-regular-holiday-nationwide-for-eidl-fitr/',
    '2026-adha': 'https://pco.gov.ph/news_releases/palace-declares-may-27-as-a-regular-holiday-for-eidl-adha-observance/',
}
DATES = {
    '2025-01-01': "New Year's Day", '2025-01-29': 'Chinese New Year',
    '2025-04-01': "Eid'l Fitr", '2025-04-09': 'Araw ng Kagitingan',
    '2025-04-17': 'Maundy Thursday', '2025-04-18': 'Good Friday', '2025-04-19': 'Black Saturday',
    '2025-05-01': 'Labor Day', '2025-05-12': 'National and local elections',
    '2025-06-06': "Eid'l Adha", '2025-06-12': 'Independence Day',
    '2025-08-21': 'Ninoy Aquino Day', '2025-08-25': 'National Heroes Day',
    '2025-10-31': "All Saints' Day Eve", '2025-11-01': "All Saints' Day", '2025-11-30': 'Bonifacio Day',
    '2025-12-08': 'Immaculate Conception', '2025-12-24': 'Christmas Eve',
    '2025-12-25': 'Christmas Day', '2025-12-30': 'Rizal Day', '2025-12-31': 'Last day of the year',
    '2026-01-01': "New Year's Day", '2026-02-17': 'Chinese New Year', '2026-03-20': "Eid'l Fitr",
    '2026-04-02': 'Maundy Thursday', '2026-04-03': 'Good Friday', '2026-04-04': 'Black Saturday',
    '2026-04-09': 'Araw ng Kagitingan', '2026-05-01': 'Labor Day', '2026-05-27': "Eid'l Adha",
    '2026-06-12': 'Independence Day', '2026-08-21': 'Ninoy Aquino Day', '2026-08-31': 'National Heroes Day',
    '2026-11-01': "All Saints' Day", '2026-11-02': "All Souls' Day", '2026-11-30': 'Bonifacio Day',
    '2026-12-08': 'Immaculate Conception', '2026-12-24': 'Christmas Eve',
    '2026-12-25': 'Christmas Day', '2026-12-30': 'Rizal Day', '2026-12-31': 'Last day of the year',
    '2027-01-01': "New Year's Day", '2027-02-06': 'Chinese New Year',
    '2027-03-25': 'Maundy Thursday', '2027-03-26': 'Good Friday', '2027-03-27': 'Black Saturday',
    '2027-04-09': 'Araw ng Kagitingan', '2027-05-01': 'Labor Day',
    '2027-06-12': 'Independence Day', '2027-08-21': 'Ninoy Aquino Day',
    '2027-08-30': 'National Heroes Day', '2027-11-01': "All Saints' Day",
    '2027-11-02': "All Souls' Day", '2027-11-30': 'Bonifacio Day',
    '2027-12-08': 'Immaculate Conception', '2027-12-24': 'Christmas Eve',
    '2027-12-25': 'Christmas Day', '2027-12-30': 'Rizal Day', '2027-12-31': 'Last day of the year',
}

# Only fixed statutory dates are used as planning estimates for unannounced years.
FIXED_RECURRING = {
    '01-01': "New Year's Day", '04-09': 'Araw ng Kagitingan',
    '05-01': 'Labor Day', '06-12': 'Independence Day',
    '08-21': 'Ninoy Aquino Day', '11-01': "All Saints' Day",
    '11-30': 'Bonifacio Day', '12-08': 'Immaculate Conception',
    '12-25': 'Christmas Day', '12-30': 'Rizal Day',
}

def planning_holiday(day):
    if day.month == 8 and day.weekday() == 0 and day.day >= 25:
        return 'National Heroes Day'
    return FIXED_RECURRING.get(day.isoformat()[5:], '')


def national_holiday(date):
    return DATES.get(date, '')
