import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';
import { getSmsPreference, resumeSmsRecipient, WorkflowApiError } from '../src/lib/workflowApi.ts';
import { POST } from '../src/app/api/[...path]/route.ts';

afterEach(() => mock.restoreAll());
const preference = (updates = {}) => ({ task_id: 'task/a', revision: 4, recipient_suppressed: true,
  sms_stop_event_id: 'SM'+'a'.repeat(32), sms_resume_requested: true, ...updates });

test('SMS suppression is read for the selected workflow and exact revision', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json(preference()));
  const result = await getSmsPreference('staff-token', 'task/a', 4);
  assert.equal(result.recipient_suppressed, true);
  assert.equal(fetch.mock.calls[0].arguments[0], '/api/staff/workflows/task%2Fa/sms-preference?revision=4');
  assert.equal(fetch.mock.calls[0].arguments[1].cache, 'no-store');
  fetch.mock.mockImplementation(async () => Response.json(preference({ revision: 5 })));
  await assert.rejects(getSmsPreference('t','task/a',4), WorkflowApiError);
});

test('resumption sends the exact stop event and verification note without executing a message', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json(preference({ recipient_suppressed: false })));
  await resumeSmsRecipient('t','task/a',4,'SM'+'a'.repeat(32),'Verified provider history and caller intent.');
  const [path, init] = fetch.mock.calls[0].arguments;
  assert.equal(path, '/api/staff/workflows/task%2Fa/sms-resume');
  assert.deepEqual(JSON.parse(init.body), { revision: 4, stop_event_id: 'SM'+'a'.repeat(32), note: 'Verified provider history and caller intent.' });
  assert.equal(fetch.mock.callCount(), 1);
});

test('the proxy exposes the inbound signature path and preserves its signed form', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => new Response('<Response/>', { headers: {'content-type':'application/xml'} }));
  const request = new Request('http://app.test/api/webhooks/twilio/inbound', { method:'POST', body:'Body=STOP',
    headers:{'Content-Type':'application/x-www-form-urlencoded','X-Twilio-Signature':'offline-signature'} });
  const result = await POST(request, { params: Promise.resolve({path:['webhooks','twilio','inbound']}) });
  assert.equal(result.status, 200);
  const [path, init] = fetch.mock.calls[0].arguments;
  assert.equal(path, 'http://localhost:8000/webhooks/twilio/inbound');
  assert.equal(init.headers.get('X-Twilio-Signature'), 'offline-signature');
  assert.equal(new TextDecoder().decode(init.body), 'Body=STOP');
});
