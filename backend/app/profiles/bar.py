"""Synthetic bar front desk; no alcohol orders, age verification or admission guarantees."""
from app.profiles.service_business import service_profile

PROFILE = service_profile(
    id='bar', name='Lantern Social', description='a bar and private-event venue',
    organization='bar', contact='guest', worker='host', workers='hosts', booking='reservation request',
    services=('Lounge Reservations', 'Private Events', 'Accessibility Planning'),
    people=('Jordan Blake', 'Casey Flores', 'Robin Hayes'), location='Lantern Lounge', address='48 Lantern Square',
    days='tue wed thu fri sat sun', start='16:00', end='23:00',
    booking_notice='Host appointments record reservation requests. Staff confirm capacity and admission separately.',
    scope='A reservation-request appointment reserves time with a host, not a table, ticket or guaranteed '
          'admission. Staff verify capacity, local age requirements and identification in person. '
          'Do not verify age by phone, collect ID images, sell alcohol or promise service of alcohol.',
    escalation='age or ID disputes, intoxication, safety concerns, refunds, complaints or a person',
    policies={'entry': 'Staff check applicable entry rules and valid identification at the venue.',
              'events': 'Share expected attendance and event needs; staff confirm capacity, pricing and deposits.',
              'transport': 'Ask staff for public transport or licensed taxi options. Never encourage impaired driving.'})
