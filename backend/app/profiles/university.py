"""Synthetic university public front desk; no student information system or academic decisions."""
from app.profiles.service_business import service_profile

PROFILE = service_profile(
    id='university', name='Northbridge University', description='a university visitor and administrative front desk',
    organization='university', contact='visitor', worker='advisor', workers='advisors', booking='advising appointment',
    services=('Admissions Advising', 'Campus Tours', 'Student Services'),
    people=('Elena Price', 'Omar Bennett', 'Jamie Walsh'), location='Northbridge Visitor Center', address='300 College Walk',
    days='mon tue wed thu fri', start='09:00', end='17:00',
    booking_notice='Appointments concern advising or visits only, not admission, enrollment or student-record access.',
    scope='Book administrative appointments and share public information only. Do not disclose grades, '
          'transcripts, financial-aid details or student schedules. A name and phone match does not '
          'authorize student-record access. Staff decide admissions, enrollment, credits and financial aid.',
    escalation='student-record requests, financial-aid decisions, safeguarding concerns, complaints or a person',
    policies={'admissions': 'An advising appointment does not submit an application or guarantee admission.',
              'student_records': 'Use the authenticated university portal or registrar process for protected records.',
              'fees': 'Staff confirm current tuition, fees and aid; the assistant cannot guarantee an award or accept payment.'})
