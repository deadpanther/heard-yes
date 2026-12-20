import { useEffect, useState } from "react";
import { MedicationEvidence } from "@/components/MedicationReconciliation";
import { getSavedMedicationReview, type SavedMedicationReview as SavedReview } from "@/lib/workflowApi";

export function SavedMedicationReview({ token, taskId, patientId, revision, onReady, onFailure }: {
  token: string; taskId: string; patientId: string; revision: number;
  onReady: (value: { taskId: string; revision: number }) => void;
  onFailure: (problem: unknown) => void;
}) {
  const [saved, setSaved] = useState<SavedReview | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let live = true;
    void getSavedMedicationReview({ token, taskId, patientId, revision }).then((next) => {
      if (live) { setSaved(next); setFailed(false); onReady({ taskId, revision }); }
    }).catch((problem: unknown) => { if (live) { setFailed(true); onFailure(problem); } });
    return () => { live = false; };
  }, [token, taskId, patientId, revision, retry, onReady, onFailure]);
  return <section className="wb-card wb-detail-section" aria-labelledby="wb-saved-medication-heading">
    <div className="wb-section-heading"><div><h2 id="wb-saved-medication-heading">Saved reconciliation evidence</h2><p>The source records captured for this exact saved review, alongside its patient reports.</p></div></div>
    {saved ? <MedicationEvidence saved={saved} /> : failed ? <div className="wb-alert wb-alert-warning"><p>Saved evidence could not be loaded. Approval and completion are unavailable until it is visible.</p><button className="wb-button wb-button-secondary" onClick={() => setRetry((value) => value + 1)}>Retry loading saved evidence</button></div> : <p role="status" className="wb-small">Loading the saved source evidence…</p>}
  </section>;
}
