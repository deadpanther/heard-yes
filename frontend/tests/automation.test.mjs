import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';
import { cancelDeliveryJob, closeDeliveryJob, getDeliveryJobs, getCommunicationPreference, scheduleReminder, setCommunicationPreference, WorkflowApiError } from '../src/lib/workflowApi.ts';
import { acknowledgeTicket } from '../src/lib/staffApi.ts';
import { POST } from '../src/app/api/[...path]/route.ts';

afterEach(() => mock.restoreAll());
const job = (updates = {}) => ({ id: 'JOB-1', kind: 'reminder', task_id: 'task/a', task_revision: 3,
  actor_id: 'staff-a', due_at: '2026-11-10T10:00:00Z', expires_at: '2026-11-10T11:00:00Z', status: 'scheduled', outcome: '', ...updates });

test('reminder scheduling binds the exact revision and delivery time without a client actor', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json(job()));
  await scheduleReminder('staff-secret', 'task/a', 3, '2026-11-10T10:00:00Z');
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, '/api/staff/workflows/task%2Fa/schedule');
  assert.equal(init.headers.Authorization, 'Bearer staff-secret');
  assert.equal(init.cache, 'no-store');
  assert.deepEqual(JSON.parse(init.body), { revision: 3, due_at: '2026-11-10T10:00:00Z' });
  fetch.mock.mockImplementation(async () => Response.json(job({ task_id: 'wrong-task' })));
  await assert.rejects(scheduleReminder('t', 'task/a', 3, '2026-11-10T10:00:00Z'), WorkflowApiError);
});

test('jobs are scoped to the selected task and cancellation never calls execute', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json({ jobs: [job()] }));
  assert.equal((await getDeliveryJobs('t', 'task/a'))[0].status, 'scheduled');
  fetch.mock.mockImplementation(async () => Response.json({ jobs: [job({ task_id: 'other-task' })] }));
  await assert.rejects(getDeliveryJobs('t', 'task/a'), WorkflowApiError);
  fetch.mock.mockImplementation(async () => Response.json(job({ status: 'cancelled' })));
  await cancelDeliveryJob('t', 'JOB-1');
  assert.equal(fetch.mock.calls.at(-1).arguments[0], '/api/staff/automation/jobs/JOB-1/cancel');
});

test('opt-outs send evidence through the authenticated channel and validate the returned scope', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json({ patient_id: 'patient/a', connector_id: 'twilio.sms', opted_out: true }));
  assert.equal(await getCommunicationPreference('t', 'patient/a', 'twilio.sms'), true);
  await setCommunicationPreference('t', 'patient/a', 'twilio.sms', true, 'Patient request');
  assert.deepEqual(JSON.parse(fetch.mock.calls[1].arguments[1].body), { connector_id: 'twilio.sms', opted_out: true, note: 'Patient request' });
  fetch.mock.mockImplementation(async () => Response.json({ patient_id: 'other', connector_id: 'twilio.sms', opted_out: true }));
  await assert.rejects(getCommunicationPreference('t', 'patient/a', 'twilio.sms'), WorkflowApiError);
});

test('callback acknowledgement uses a POST and preserves the recorded owner', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json({ ticket_id: 'ESC-1', status: 'open', urgency: 'routine',
    reason: 'Synthetic concern', created_at: '2026-11-10', acknowledged_at: '2026-11-10', acknowledged_by: 'staff-a', revision: 2 }));
  const result = await acknowledgeTicket('t', 'ESC-1', 1);
  assert.equal(result.acknowledged_by, 'staff-a');
  assert.equal(fetch.mock.calls[0].arguments[0], '/api/staff/tickets/ESC-1/acknowledge');
  assert.equal(fetch.mock.calls[0].arguments[1].method, 'POST');
});

test('the proxy forwards only the declared operational actions', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json({ ok: true }));
  for (const parts of [['staff','workflows','task-a','schedule'], ['staff','automation','jobs','job-a','cancel'], ['staff','automation','jobs','job-a','close'], ['staff','tickets','ESC-1','acknowledge'], ['staff','communication-preferences','patient-a']]) {
    const request = new Request('http://app.test/api/' + parts.join('/'), { method: 'POST', body: '{}' });
    assert.equal((await POST(request, { params: Promise.resolve({ path: parts }) })).status, 200);
  }
  assert.equal(fetch.mock.callCount(), 5);
});

test('closing an uncertain job records verification without executing or resending', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json(job({ status: 'closed' })));
  await closeDeliveryJob('t', 'JOB-1', 'Checked the provider and reconciled the workflow.');
  const [path, init] = fetch.mock.calls[0].arguments;
  assert.equal(path, '/api/staff/automation/jobs/JOB-1/close');
  assert.deepEqual(JSON.parse(init.body), { note: 'Checked the provider and reconciled the workflow.' });
  assert.equal(fetch.mock.callCount(), 1);
});
