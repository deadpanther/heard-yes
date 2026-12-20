"""Synthetic pilot rehearsal: drive real booking, reminder and callback flows on disposable data.

This package is evidence of synthetic behavior only. It is not strong patient authentication, a
live model, EHR, voice or delivery validation, or acceptance for real patient use. Start it with
`scripts/rehearse_pilot.py` (docs/pilot-rehearsal.md); never point it at an existing database.
Nothing here may import `app.core.config` at package import: the child entry configures the
environment before settings are created.
"""
