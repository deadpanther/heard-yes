import { type FormEvent, useState } from "react";
import type { JsonObject, JsonValue, MedicationDisposition, MedicationSnapshot, MedicationSource, SavedMedicationReview } from "@/lib/workflowApi";

const DISPOSITIONS: readonly { value: MedicationDisposition; label: string }[] = [
  { value: "taking_as_listed", label: "Patient reports taking as listed" },
  { value: "reports_not_taking", label: "Patient reports not taking" },
  { value: "needs_clarification", label: "Needs clarification" },
];

function conceptText(value: JsonValue | undefined): string {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "Not supplied";
  if (Array.isArray(value.coding)) {
    const codes = value.coding.flatMap((item) => item && typeof item === "object" && !Array.isArray(item) && typeof item.code === "string" ? [item.code] : []);
    if (codes.length) return codes.join(", ");
  }
  return typeof value.text === "string" ? value.text : "Not supplied";
}
function SourceEvidence({ source }: { source: MedicationSource }) {
  const doses = source.data.dosageInstruction ?? source.data.dosage;
  const doseTexts = Array.isArray(doses) ? doses.flatMap((dose) => dose && typeof dose === "object" && !Array.isArray(dose) && typeof dose.text === "string" ? [dose.text] : []) : [];
  return <>
    <dl className="wb-source-facts">
      <div><dt>Source type</dt><dd>{source.resource_type}</dd></div>
      {source.resource_type === "AllergyIntolerance" ? <>
        <div><dt>Clinical status</dt><dd>{conceptText(source.data.clinicalStatus)}</dd></div>
        <div><dt>Verification status</dt><dd>{conceptText(source.data.verificationStatus)}</dd></div>
      </> : <>
        <div><dt>Record status</dt><dd>{typeof source.data.status === "string" ? source.data.status : "Not supplied"}</dd></div>
        <div><dt>Source dose instructions</dt><dd>{doseTexts.length ? doseTexts.join("; ") : "Text not supplied. Inspect the structured source details."}</dd></div>
        {source.data.doNotPerform === true && <div><dt>Prohibiting order</dt><dd>This source prohibits the medication action.</dd></div>}
      </>}
    </dl>
    <details className="wb-source-record">
    <summary><span>Structured source details</span><small>{source.source_reference}{source.recorded_at ? ` · recorded ${source.recorded_at}` : " · source date unavailable"}</small></summary>
    <pre className="wb-source">{JSON.stringify(source.data, null, 2)}</pre>
    </details>
  </>;
}

export function MedicationEvidence({ saved }: { saved: SavedMedicationReview }) {
  const { snapshot, reconciliation } = saved;
  return <div className="wb-medication-form">
    <div className="wb-medication-meta"><span className="wb-tag">Saved review · revision {saved.revision}</span><span>Evidence captured {snapshot.captured_at}</span></div>
    {snapshot.medications.map((source) => <article className="wb-medication-item" key={source.source_reference}>
      <h3>{source.label}</h3><SourceEvidence source={source} />
      {!source.review_required ? <p className="wb-small">Excluded from patient-use reconciliation because this source is marked entered-in-error or prohibits the action.</p> : <>
        {reconciliation.reviews.filter((review) => review.source_reference === source.source_reference).map((review, index) => <div className="wb-saved-report" key={index}>
          <strong>{DISPOSITIONS.find((item) => item.value === review.disposition)?.label}</strong>
          {review.patient_report && <p>{review.patient_report}</p>}
        </div>)}
        {!reconciliation.reviews.some((review) => review.source_reference === source.source_reference) && <p className="wb-small">No patient-use review has been saved for this source.</p>}
      </>}
    </article>)}
    <h3>Allergy evidence</h3>
    {snapshot.allergies.length === 0 && <p className="wb-small">No allergy entries were returned. This is not an assertion of no known allergies.</p>}
    {snapshot.allergies.map((source) => <article className="wb-medication-item" key={source.source_reference}><h3>{source.label}</h3><SourceEvidence source={source} /></article>)}
    <p className="wb-small">Allergy review attestation: {reconciliation.allergies_reviewed ? "recorded" : "not recorded"}.</p>
    {snapshot.unavailable.length > 0 && <p className="wb-alert wb-alert-warning">Unavailable evidence: {snapshot.unavailable.join(", ")}. Approval is blocked.</p>}
    {snapshot.issues.length > 0 && <ul className="wb-small">{snapshot.issues.map((issue) => <li key={issue}>{issue}</li>)}</ul>}
    <h3>Additional patient-reported medications</h3>
    {reconciliation.reported_additions.length ? <ul className="wb-small">{reconciliation.reported_additions.map((item, index) => <li key={index}>{item}</li>)}</ul> : <p className="wb-small">No additions reported in this review.</p>}
    {reconciliation.note && <p className="wb-saved-report">{reconciliation.note}</p>}
  </div>;
}

export function MedicationReconciliation({ snapshot, disabled, onSave }: {
  snapshot: MedicationSnapshot; disabled: boolean; onSave: (reconciliation: JsonObject) => Promise<void>;
}) {
  const [choices, setChoices] = useState<Record<string, MedicationDisposition | "">>({});
  const [error, setError] = useState<string | null>(null);
  const ready = snapshot.medications.filter((item) => item.review_required).every((item) => Boolean(choices[item.source_reference]));
  const incomplete = snapshot.unavailable.length > 0 || snapshot.issues.length > 0;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (disabled || !ready) return;
    const form = new FormData(event.currentTarget);
    const additions = String(form.get("reported_additions") ?? "").split("\n").map((line) => line.trim()).filter(Boolean);
    if (additions.length > 50 || additions.some((line) => line.length > 200)) {
      setError("Use at most 50 patient-reported items, each with at most 200 characters."); return;
    }
    setError(null);
    await onSave({ snapshot_id: snapshot.id, reviews: snapshot.medications.flatMap((source, index) => source.review_required ? [{
      source_reference: source.source_reference, disposition: choices[source.source_reference] ?? "needs_clarification",
      patient_report: String(form.get(`report-${index}`) ?? "").trim() || null,
    }] : []), reported_additions: additions, allergies_reviewed: form.get("allergies_reviewed") === "on",
      note: String(form.get("review_note") ?? "").trim() || null });
  }
  return <form className="wb-medication-form" onSubmit={(event) => void submit(event)}>
    <div className="wb-medication-meta"><span className="wb-tag">Unsaved reconciliation</span><span>{snapshot.source} · captured {snapshot.captured_at}</span></div>
    <p className="wb-small">Review source records alongside the patient’s report. “Not taking” records what the patient said; it does not discontinue an order.</p>
    {incomplete && <div className="wb-alert wb-alert-warning" role="status"><strong>Evidence is incomplete. Approval is blocked.</strong>{snapshot.unavailable.length > 0 && <p>Unavailable: {snapshot.unavailable.join(", ")}. This does not mean no records exist.</p>}{snapshot.issues.length > 0 && <ul>{snapshot.issues.map((issue) => <li key={issue}>{issue}</li>)}</ul>}</div>}
    <fieldset disabled={disabled}>
      <legend>Medication sources <span className="wb-revision">{snapshot.medications.length}</span></legend>
      {snapshot.medications.length === 0 && <p className="wb-small">No medication entries were returned. Check source coverage and the patient’s account before drawing conclusions.</p>}
      {snapshot.medications.map((source, index) => <article className="wb-medication-item" key={source.source_reference}>
        <h3>{source.label}</h3><SourceEvidence source={source} />
        {source.review_required ? <><label className="wb-field" htmlFor={`wb-med-choice-${index}`}><span>Patient-reported use</span><select id={`wb-med-choice-${index}`} value={choices[source.source_reference] ?? ""} required onChange={(event) => {
          const value = DISPOSITIONS.find((item) => item.value === event.target.value)?.value ?? "";
          setChoices((previous) => ({ ...previous, [source.source_reference]: value }));
        }}><option value="">Choose after review…</option>{DISPOSITIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
        <label className="wb-field" htmlFor={`wb-med-report-${index}`}><span>Patient’s account or discrepancy <small>optional</small></span><textarea id={`wb-med-report-${index}`} name={`report-${index}`} rows={2} maxLength={4000} /></label></> : <p className="wb-small">Excluded from patient-use reconciliation because this source is marked entered-in-error or prohibits the action.</p>}
      </article>)}
      <label className="wb-field" htmlFor="wb-med-additions"><span>Additional patient-reported medications</span><textarea id="wb-med-additions" name="reported_additions" rows={3} maxLength={10050} /><small>One item per line. These reports remain separate from the source medication list.</small></label>
    </fieldset>
    <fieldset disabled={disabled}>
      <legend>Allergy sources <span className="wb-revision">{snapshot.allergies.length}</span></legend>
      {snapshot.allergies.length === 0 && <p className="wb-small">No allergy entries were returned. An empty response is not an assertion of no known allergies.</p>}
      {snapshot.allergies.map((source) => <article className="wb-medication-item" key={source.source_reference}><h3>{source.label}</h3><SourceEvidence source={source} /></article>)}
      <label className="wb-checkbox" htmlFor="wb-med-allergies"><input id="wb-med-allergies" name="allergies_reviewed" type="checkbox" /><span>I reviewed the allergy evidence and the patient’s reported allergies. Missing evidence still prevents approval.</span></label>
      <label className="wb-field" htmlFor="wb-med-note"><span>Reconciliation note <small>optional</small></span><textarea id="wb-med-note" name="review_note" rows={3} maxLength={4000} /></label>
    </fieldset>
    {error && <div role="alert" className="wb-alert wb-alert-error">{error}</div>}
    <div className="wb-form-footer"><p>Saving clears the previous approval. Unresolved items can be saved for follow-up; a clinician must approve the exact completed review.</p><button className="wb-button wb-button-primary" disabled={disabled || !ready}>Save reconciliation for review</button></div>
  </form>;
}
