import type { WorkflowTask } from "./workflowApi";

export function searchRequests(tasks: readonly WorkflowTask[], query: string): WorkflowTask[] {
  const needle = query.trim().toLocaleLowerCase();
  return tasks.filter((task) => !needle || [task.title, task.id, task.patient_id ?? ""]
    .some((value) => value.toLocaleLowerCase().includes(needle)));
}
