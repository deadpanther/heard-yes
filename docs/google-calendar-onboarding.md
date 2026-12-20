# Google Calendar onboarding

The `google.calendar` connector mirrors a staff-approved appointment into one configured
Google calendar. It writes a private event with no attendees and sends no invitations
(`sendUpdates=none`). The mirror holds no patient name or message body. The EHR stays the
booking source. A calendar event never proves that a slot is available or booked.

This guide covers operator-provisioned OAuth refresh credentials and the offline and read-only
diagnostics. Browser consent enrollment, encrypted token storage and calendar-sourced booking
are not part of this increment.

## What the application does

- **Fixed endpoints only.** Token refresh uses `POST https://oauth2.googleapis.com/token`.
  Calendar requests go to `https://www.googleapis.com/calendar/v3`. No caller, model, chat
  message or API request can supply an endpoint or a credential.
- **Bounded, process-local cache.** Each `IntegrationHub` keeps at most one access token in
  memory. The token is never written to disk or a database. It lives for the lifetime Google
  reports, capped at 3600 seconds, and is refreshed 60 seconds before it expires. Concurrent
  callers wait for one in-flight refresh and share its result.
- **Shared failures.** After a failed refresh, callers within the next 15 seconds get the same
  safe error without another token request.
- **No network on startup or catalog.** Building the hub, listing the catalog and the
  `configured` check make no network calls.
- **A refresh is not a write.** The refresh runs before any calendar request. If it is revoked
  (`invalid_grant`), rejected, malformed or unreachable, the task fails with
  `uncertain=false`, and no calendar change was attempted.
- **Safe errors.** Errors carry only a fixed message and the HTTP status. They never include a
  provider response body, access token, refresh token or client secret.
- **No automatic replay.** A calendar `401` clears the cached token and fails the task. The
  write is not resent. A later, separately approved attempt gets a fresh token. A timeout after
  sending is reported as `uncertain` for staff to reconcile, as before.
- **Static tokens still work.** `GOOGLE_CALENDAR_ACCESS_TOKEN` alone keeps the earlier
  behavior: your own tooling refreshes the token, and the hub never contacts the token
  endpoint.

## Supported setup

1. In Google Cloud, enable the Google Calendar API and create an OAuth client for your
   organization.
2. Choose the calendar. Use a dedicated secondary calendar for the mirror, not a staff
   member's personal primary calendar. Note its calendar ID. `primary` also works.
3. Obtain a refresh token **outside this application**. Use your organization's OAuth consent
   process, signed in as the account that owns or can edit that calendar, and request offline
   access. The connector needs the `https://www.googleapis.com/auth/calendar.events` scope,
   which lets it insert and list events. `calendar.events.owned` also works for calendars that
   account owns. `calendars.get` scopes are not needed.
4. Store these as protected runtime configuration: a secret manager or the deployment's
   environment, never source control or chat.

   ```
   GOOGLE_CALENDAR_ID=<calendar id>
   GOOGLE_OAUTH_CLIENT_ID=<id>.apps.googleusercontent.com
   GOOGLE_OAUTH_CLIENT_SECRET=<client secret>
   GOOGLE_OAUTH_REFRESH_TOKEN=<refresh token>
   ```

   Set all three `GOOGLE_OAUTH_*` values or none of them. A partial set disables the connector;
   it does not fall back to a static token. When all three are set, they override
   `GOOGLE_CALENDAR_ACCESS_TOKEN`.
5. Restart the backend. Credentials are read when the hub is created.
6. Run the diagnostics below.

## Diagnostics

Run these from `backend/` with the same environment as the server.

```
python -m app.integrations.google_check
```

The default check is offline. It reports the authentication mode (`refresh`, `static`,
`incomplete` or `missing`), the status of each setting (`present`, `missing` or `malformed`)
and `ready`. It never prints a value, not even the calendar ID or client ID. It exits with `0`
only when ready.

```
python -m app.integrations.google_check --verify-read
```

This option contacts Google:

- **Refresh mode:** one `POST` to `https://oauth2.googleapis.com/token` to get an access token.
  This is a credential exchange, not a calendar change. The token is not printed or saved.
- **Then:** one
  `GET https://www.googleapis.com/calendar/v3/calendars/<id>/events?maxResults=1&fields=kind`.
  The response body is never read, so no event content is printed or saved.

The result is `read_ok`, `unauthorized`, `forbidden`, `calendar_not_found`, `provider_error`,
`token_refresh_failed`, `connection_failed` or `skipped`. The report always says
`"write_verified": false`. A successful read does not prove the account can create events on
this calendar, and it says nothing about booking availability. The first approved mirror is the
first write evidence. Review it in the task history and in the calendar.

## Keeping credentials valid

Google may invalidate a refresh token early. Causes include revoked access, six months unused,
too many tokens issued for one client and account, and an admin restriction. For an external
app in the **Testing** publishing status, Google issues refresh tokens that expire in 7 days.
See [Google's expiration rules](https://developers.google.com/identity/protocols/oauth2#expiration).
When a token expires, mirror tasks fail with "Google rejected the refresh token (revoked or
expired)" and nothing is written. To recover, issue a new refresh token, update
`GOOGLE_OAUTH_REFRESH_TOKEN`, restart, and run the diagnostics again. Then let staff re-approve
the failed tasks. They are never resent automatically.

To rotate the client secret, update `GOOGLE_OAUTH_CLIENT_SECRET`, restart, and run the
diagnostics with `--verify-read`.

## Remaining gates

- **Browser OAuth consent enrollment:** a hosted callback and encrypted per-business token
  storage. This is a later milestone. Until then, refresh tokens are operator-managed runtime
  secrets.
- **Live-provider evidence:** a real Google client, calendar and consent, exercised by an
  operator. Every test here uses `httpx.MockTransport`. No Google endpoint was called during
  development.
- **Google Calendar as a booking source:** a later milestone. The connector remains a mirror.
- **Scope classification and app verification:** check them in the Google Auth platform console
  for your client type and user type.
