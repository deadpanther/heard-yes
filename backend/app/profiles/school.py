"""Synthetic school public-facing front desk; adult contacts, not pupil-record access."""
from app.profiles.service_business import service_profile

PROFILE = service_profile(
    id='school', name='Cedar Grove School', description='a school admissions and visitor front desk',
    organization='school', contact='visitor', worker='coordinator', workers='coordinators', booking='visit',
    services=('Admissions Visits', 'Campus Tours', 'Family Meetings'),
    people=('Amelia Ross', 'Daniel Ortiz', 'Riley Wells'), location='Cedar Grove Welcome Center', address='75 Cedar Avenue',
    days='mon tue wed thu fri', start='09:00', end='16:00',
    booking_notice='Appointments concern visits only, not enrollment or access to pupil records.',
    scope='Book public visits for the verified adult contact only. Do not reveal pupil attendance, grades, '
          'schedules, addresses, safeguarding notes or pickup permissions. A name and phone match does '
          'not prove guardianship. Route pupil-specific requests and enrollment decisions to authorized staff.',
    escalation='safeguarding concerns, bullying, pickup changes, pupil-record requests, complaints or a person',
    policies={'admissions': 'Staff explain the application process and decide placement; a visit is not enrollment.',
              'visitors': 'Check in at the welcome center. Staff verify visitor identification and access.',
              'records': 'Use the school-approved authenticated process for pupil records and guardian permissions.'})
