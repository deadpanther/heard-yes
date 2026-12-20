import { brand } from '@/lib/brand';
import { type FormEvent, useEffect, useRef, useState } from 'react';
import { cancelDeliveryJob, closeDeliveryJob, getCommunicationPreference, getDeliveryJobs, getSmsPreference, resumeSmsRecipient, scheduleReminder, setCommunicationPreference,
  type DeliveryJob, type SmsPreference, type WorkflowTask } from '@/lib/workflowApi';

export function CommunicationDelivery({ token, task, enabled, onFailure }: {
  token: string; task: WorkflowTask; enabled: boolean; onFailure: (problem: unknown) => void;
}) {
  const [jobs, setJobs] = useState<DeliveryJob[]>([]);
  const [optedOut, setOptedOut] = useState<boolean | null>(null);
  const [smsPreference, setSmsPreference] = useState<SmsPreference | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [reload, setReload] = useState(0);
  const live = useRef(true);
  const lock = useRef(false);
  const connector = typeof task.payload.connector_id === 'string' ? task.payload.connector_id : '';
  const patient = task.patient_id;
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  useEffect(() => {
    let current = true;
    void Promise.all([getDeliveryJobs(token, task.id), patient ? getCommunicationPreference(token, patient, connector) : Promise.resolve(null), connector === 'twilio.sms' ? getSmsPreference(token, task.id, task.revision) : Promise.resolve(null)]).then(([nextJobs, preference, sms]) => {
      if (current) { setJobs(nextJobs); setOptedOut(preference); setSmsPreference(sms); }
    }).catch((problem: unknown) => { if (current) onFailure(problem); });
    return () => { current = false; };
  }, [token, task.id, task.revision, patient, connector, reload, onFailure]);
  async function run(action: () => Promise<unknown>, success: string) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setNotice('');
    try { await action(); if (live.current) { setNotice(success); setReload((value) => value + 1); } }
    catch (problem) { if (live.current) onFailure(problem); }
    finally { if (live.current) { lock.current = false; setBusy(false); } }
  }
  function schedule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = new FormData(event.currentTarget).get('due');
    const due = typeof value === 'string' ? new Date(value) : null;
    if (!due || !Number.isFinite(due.getTime())) return;
    void run(() => scheduleReminder(token, task.id, task.revision, due.toISOString()), 'Delivery scheduled. Appointment and consent will be checked again before sending.');
  }
  function preference(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!patient || optedOut === null) return;
    const note = String(new FormData(event.currentTarget).get('note') ?? '').trim();
    void run(() => setCommunicationPreference(token, patient, connector, !optedOut, note), 'Channel preference recorded. Messages already in flight cannot be recalled.');
  }
  return <section className="wb-card wb-detail-section"><div className="wb-section-heading"><div><h2>Delivery timing and preferences</h2><p>Schedule the exact approved appointment reminder. Cancel its waiting job before attempting manual delivery.</p></div></div>
    {notice && <p className="wb-alert wb-alert-success" role="status">{notice}</p>}
    {!enabled && <p className="wb-small">Automatic delivery is disabled on this server. Existing jobs and channel preferences remain visible.</p>}
    {enabled && task.status === 'approved' && patient && task.payload.appointment_id && <form onSubmit={schedule}>
      <label className="wb-field" htmlFor="wb-reminder-due"><span>Send at (your device’s local time)</span><input id="wb-reminder-due" name="due" type="datetime-local" required disabled={busy} /></label>
      <p className="wb-small">Only an active personal staff identity can schedule delivery. Appointment changes, opt-outs, and an expired delivery window stop the job.</p>
      <button className="wb-button wb-button-primary" disabled={busy || optedOut !== false || smsPreference?.recipient_suppressed === true}>Schedule approved reminder</button>
    </form>}
    {jobs.length > 0 && <ul className="wb-delivery-jobs">{jobs.map((job) => <li key={job.id}><strong>{job.status}</strong><p>{new Date(job.due_at).toLocaleString()} · approved revision {job.task_revision}</p><p>{job.outcome || 'Waiting for the configured worker.'}</p>{job.status === 'scheduled' && <button className="wb-button wb-button-secondary" disabled={busy} onClick={() => void run(() => cancelDeliveryJob(token, job.id), 'Waiting job cancelled. No completed action was reversed.')}>Cancel waiting delivery</button>}{job.status === 'uncertain' && <form onSubmit={(event) => {
      event.preventDefault();
      const note = String(new FormData(event.currentTarget).get('verification') ?? '').trim();
      void run(() => closeDeliveryJob(token, job.id, note), 'Uncertain job closed after your verification. No action was resent.');
    }}><p>First reconcile any uncertain workflow using the external provider evidence. Closing this job records your verification without retrying a send.</p><label className="wb-field" htmlFor={`wb-job-close-${job.id}`}><span>Verification evidence</span><textarea id={`wb-job-close-${job.id}`} name="verification" required maxLength={1000} readOnly={busy} rows={2} /></label><button className="wb-button wb-button-secondary" disabled={busy || task.status === 'running' || task.status === 'uncertain'}>Close verified uncertain job</button></form>}</li>)}</ul>}
    {smsPreference?.recipient_suppressed && <form onSubmit={(event) => {
      event.preventDefault();
      const stopId = smsPreference.sms_stop_event_id;
      if (!stopId) return;
      const note = String(new FormData(event.currentTarget).get('sms_note') ?? '').trim();
      void run(() => resumeSmsRecipient(token, task.id, task.revision, stopId, note), `SMS verification recorded. Current recipient and ${brand.contactLabel.toLowerCase()} preferences were refreshed; nothing was sent.`);
    }}><div className="wb-alert wb-alert-warning"><strong>This SMS number is suppressed by an inbound opt-out.</strong><p>It applies even if another {brand.contactLabel.toLowerCase()} shares this number. {smsPreference.sms_resume_requested ? 'A signed resumption request was received. Verify it before clearing the number-level block.' : 'No signed resumption request is pending. The number remains blocked.'}</p></div><label className="wb-field" htmlFor="wb-sms-resume-note"><span>Verification evidence for the latest STOP event</span><textarea id="wb-sms-resume-note" name="sms_note" required maxLength={1000} readOnly={busy} rows={2} /></label><p className="wb-small">Only personal staff identities may verify resumption. This does not clear {brand.contactLabel.toLowerCase()}-specific opt-outs, approve a message, or restart cancelled jobs.</p><button className="wb-button wb-button-secondary" disabled={busy || !smsPreference.sms_resume_requested}>Verify SMS resumption for this number</button></form>}
    {patient && <form onSubmit={preference}><h3>{brand.contactLabel} channel preference</h3><p className="wb-small">{optedOut === null ? 'Loading preference…' : optedOut ? `This ${brand.contactLabel.toLowerCase()} has opted out of this channel.` : 'No channel opt-out is recorded. Each message still requires its own consent and approval.'}</p><label className="wb-field" htmlFor="wb-channel-note"><span>Evidence note</span><textarea id="wb-channel-note" name="note" rows={2} maxLength={1000} required readOnly={busy} /></label><button className="wb-button wb-button-secondary" disabled={busy || optedOut === null}>{optedOut ? 'Record renewed consent for this channel' : 'Record channel opt-out'}</button></form>}
  </section>;
}
