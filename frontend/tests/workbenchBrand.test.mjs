import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { brandFor } from "../src/lib/brand.ts";
import { uiFor } from "./uiLoader.mjs";

for (const profile of ["restaurant", "bar", "school", "university"]) {
  test(`${profile} staff login and task summary show the right business and contact labels`, () => {
    const { WorkflowWorkbench, TaskSummary, CommunicationDelivery } = uiFor(profile)("WorkflowWorkbench");
    const login = renderToStaticMarkup(React.createElement(WorkflowWorkbench));
    assert.ok(login.includes(brandFor(profile).businessName));
    assert.doesNotMatch(login, /Meridian Health|Patient reference|Patient requests/);
    const summary = renderToStaticMarkup(React.createElement(TaskSummary, { task: {
      id: "request-1", kind: "intake", title: "Visit request", status: "submitted", revision: 1,
      patient_id: "contact-1", assigned_to: null, created_by: "staff", approval: null, receipt: null,
    } }));
    assert.ok(summary.includes(`${brandFor(profile).contactLabel} reference`));
    assert.doesNotMatch(summary, /Patient reference|Meridian/);
    const delivery = renderToStaticMarkup(React.createElement(CommunicationDelivery, { token: "synthetic-staff",
      task: { id: "message-1", revision: 1, status: "submitted", patient_id: "contact-1", payload: { connector_id: "sandbox.message" } },
      enabled: false, onFailure: () => {},
    }));
    assert.ok(delivery.includes(`${brandFor(profile).contactLabel} channel preference`));
    assert.doesNotMatch(delivery, /Patient channel preference/);
  });
}
