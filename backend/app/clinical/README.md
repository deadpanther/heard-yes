# Read-only clinical snapshots

`reader_from_ehr(ehr).read(patient_id)` reads from the currently selected EHR instance. Authorization belongs to the authenticated staff route; the legacy caller name/date-of-birth match must not expose this broader chart.

The FHIR reader uses body-based patient searches and exact patient-reference checks for medication requests/statements, allergies, conditions, observations, diagnostic reports, and document references. It returns resource IDs, versions, source references, dates, and bounded structured fields. It does not follow attachment URLs, infer absent history, or interpret results as treatment advice. Unsupported modifiers cause a record to be withheld rather than silently changing its meaning.

`unavailable` lists unsupported, denied, malformed, truncated, or incomplete components. Successful supported searches with no results are different from unavailable components. A server that ignores the patient filter cannot leak another patient's records; the affected component is marked incomplete.

The scheduling mock has no implicit clinical chart. SQLite therefore reports these components unavailable unless explicitly populated with synthetic resources. `initialize_synthetic_chart(path)` creates empty fixture tables. Populate `clinical_resources(patient_id, resource_type, resource_id, resource_json)` with patient-scoped FHIR-shaped records. `clinical_resource_coverage(patient_id, resource_type)` declares known available components, including known-empty ones. Missing coverage remains unknown even if some records are shown.

The snapshot omits narrative HTML, embedded binary data, and unrecognized fields. It is a bounded structured view with provenance, not a complete clinical record or a medication safety engine. Clinical decisions require the authoritative source and validated clinical workflow.
