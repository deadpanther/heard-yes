# Set up a business front desk

Open `/admin` and sign in with a personal admin credential. The setup has five steps:

1. **Business details:** review the current business type, enter a name, description,
   website, public contacts, opening-hours information and published services.
2. **Use case & knowledge:** choose a primary focus and add public FAQs or service facts.
3. **Voice & AI:** customize the welcome and choose a conversation pace. Model IDs,
   Cartesia voice IDs and end-of-turn parameters are under advanced settings.
4. **Connections:** review available channels, missing server configuration, permissions
   and destinations. Turn unused connections off, then save.
5. **Review & publish:** check the business, purpose, connections and booking source.
   Save setup, then open the saved client.

The primary purpose guides the conversation; it does not add permissions or remove
the business’s existing host-controlled actions. Clinical policy, verification, consent,
staff approvals and code-written booking confirmations remain in place.

Public contact, service and knowledge fields start blank. Replace the starter business
name with your own and enter only your published facts. Sample booking records remain
labelled as demo data and do not become your organization’s public contact information.
The welcome preview uses the current business type’s actual welcome template.

## What publishing changes

Business facts, use-case focus, model routing and voice controls are captured for new
conversations. Existing conversations keep their saved configuration. The business name
appears in the client header, page title, introduction and default welcome. Eager and lazy
agent prompts use the captured name and public facts, and the business-information tool
returns them. Outgoing calls use the business name while retaining their identity-check
script. A custom welcome overrides the domain’s default browser/incoming-call welcome.

Public contact addresses, opening-hours text and service descriptions do not move
appointments or create bookable resources. Actual venues, staff and available times
come from the configured record system. A **Demo booking records** label means the
starter’s synthetic records are still active.

The sidebar is an illustrative draft preview. The domain template generates the actual
default welcome. Save before opening the client to preview published settings.

## Set up a different business type

The installed types are healthcare, salon/wellness, restaurant, bar/events, school and
university. Each uses its own records and deployment. Selecting another type opens a
new-workspace planner; it does not reinterpret the current workspace’s records.

Enter a business name, deployment hostname and IANA time zone, then download the plan.
The ZIP contains:

- `businesses.json`, compatible with `scripts/business_stack.py`;
- a uniquely named, blank-credential environment template;
- `business.json`, importable in the matching new workspace;
- operator deployment instructions.

The plan does not start servers, configure DNS, install plugins or copy credentials.
Your operator supplies separate credentials and reviews access controls before starting
the isolated stack. Use your own hostname instead of the example before deployment.
The new admin can import `business.json`, review its details and publish. Importing a
different industry into the current workspace is refused. Only version-1 setup files
are accepted by this importer.

## Connection states and controls

**Local preview** is simulated; nothing is sent externally. **Server configured** means
prerequisite configuration is present, not that provider access or delivery was verified.
**Setup needed** identifies missing server setup. **Turned off** is a workspace restriction.

Connection preferences are checked again before dispatch, including for tasks approved
before the preference changed. Turning a connection off does not recall a dispatch already
in progress. Re-enabling it does not retry a failed or uncertain task automatically.

Email needs a sending account, sender and SMTP setup; a recipient alone is insufficient.
SMS needs the configured Twilio account and number. Google/Microsoft calendars mirror
approved events without supplying appointment availability. Outbound calls need a SIP
trunk, voice services and staff-approved consented requests. Phone-connector preferences
do not disable browser speech input or incoming-call handoff policy.

Setup dialogs list the actual server setting names and declared permissions, data
categories and destinations. They never display credential values. Credentials remain
server-managed; OAuth consent and credential storage are not implemented in this UI.
Installed plugins remain trusted server code. Permission declarations are not an OS or
network sandbox. Unreviewed MCP installation and e-prescribing remain unavailable.

## Compatibility and recovery

The original agent-configuration API remains supported. When an older client omits the
new business or connection fields, the server preserves their saved values. Configuration
history is revisioned, and stale saves retain edits until an explicit discard/reload.
If saved industry or use-case data no longer matches the running workspace, the editor
prepares a repair draft from the current defaults. Review and save it to repair setup.
Signing out or leaving through workspace navigation asks before discarding manual edits.
If a save response cannot be confirmed, reload the revision before retrying; a missing
response does not prove that the save failed.

The business type is checked against the current runtime on save and capture. Changing
the website or public business name does not change the clinic/workspace ID, storage
binding or profile. Provider credentials, per-role overrides and booking sources remain
server-managed. See [admin recovery and deployment limits](admin-configuration.md).
