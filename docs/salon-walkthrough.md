# Salon profile walkthrough

This walkthrough shows how the existing salon profile works, using only
the fictional records that ship with the project. No model key is
needed: the keyless demo mode runs the same profile interfaces.

For the general profile contract, see
[Business profiles](business-profiles.md). This page only covers the
salon example.

## Run the salon demo

From a fresh checkout:

```bash
cd backend
BUSINESS_PROFILE=salon DATABASE_PATH=data/salon.db uv run uvicorn app.main:app
```

In a second terminal:

```bash
cd frontend
NEXT_PUBLIC_BUSINESS_PROFILE=salon npm run dev
```

With Docker Compose, set `BUSINESS_PROFILE=salon` in `backend/.env`,
and in the shell or root `.env` for the frontend build argument. Use a
separate `DATABASE_PATH` for the salon: a database belongs to one
business, and startup refuses a database created for another profile.

## What the salon profile supplies

The salon profile (`backend/app/profiles`) plugs salon wording and data
into the same interfaces every profile uses:

- **Service names** come from the profile's visit reasons, so callers
  ask for salon services such as a balayage or a haircut instead of
  generic appointments. The profile also supplies the stylists in its
  provider directory, for example Ana.
- **Fictional customers** seed the SQLite store as mock data. They are
  invented records for the demo, not real people; for example Emma
  Wilson with phone number 415 555 0142.
- **Phone-based verification**: the salon profile's identity factor is
  `phone`, so the verify tool asks for a phone number instead of a
  date of birth. Matching needs exactly one customer record with that
  name whose last 10 phone digits match.
- **Roles**: the salon exposes workflow roles such as intake,
  messages, billing, and knowledge, on top of the supervisor and
  scheduling roles that always exist. Stylists have no provider title,
  so they are recognised by name alone.

## Try it

With the demo running, try a request like:

> I'd like a balayage with Ana on Saturday. I'm Emma Wilson, 415 555 0142.

What happens, step by step:

1. The service name (balayage) and stylist (Ana) are recognised from
   the salon profile's visit reasons and directory.
2. Emma Wilson is verified by phone: the name plus the last 10 digits
   of 415 555 0142 must match exactly one fictional customer record.
3. Scheduling then works as it does for any profile, using the
   salon's services, stylists, and opening policies.

Try a wrong phone number for Emma Wilson as well: verification should
fail, which shows the phone check is really being applied.

## Evidence

The salon case in `tests/test_demo_mode.py` covers this behaviour
without a model key. Run it with:

```bash
cd backend
uv run pytest tests/test_demo_mode.py -k salon
```
