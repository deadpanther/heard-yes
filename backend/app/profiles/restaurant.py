"""Synthetic restaurant front desk; seating and party capacity remain staff-confirmed."""
from app.profiles.service_business import service_profile

PROFILE = service_profile(
    id='restaurant', name='Juniper Table', description='a neighborhood restaurant',
    organization='restaurant', contact='guest', worker='host', workers='hosts', booking='reservation request',
    services=('Dining Reservations', 'Private Dining', 'Event Planning'),
    people=('Maya Brooks', 'Leo Santos', 'Nina Park'), location='Juniper Dining Room', address='120 Garden Lane',
    days='tue wed thu fri sat sun', start='12:00', end='21:00',
    booking_notice='Host appointments record reservation requests. Staff confirm tables and seating separately.',
    scope='A reservation-request appointment reserves time with a host, not a table or guaranteed seating. '
          'Record party size, preferred dining time and accessibility needs for staff confirmation. '
          'Never guarantee allergen-free preparation; ask staff about ingredients and cross-contact.',
    escalation='food-allergy concerns, large parties, refunds, complaints or a person',
    policies={'reservations': 'Staff confirm table availability, party size, seating and any deposit after review.',
              'menu': 'Seasonal dishes and vegetarian options; ask staff for the current menu and ingredient details.',
              'cancellation': 'Cancel a host appointment here; contact staff about a confirmed dining reservation.'})
