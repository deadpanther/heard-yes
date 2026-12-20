import type { Metadata } from "next";
import { WorkflowWorkbench } from "@/components/WorkflowWorkbench";
import { brand } from "@/lib/brand";
import "@/components/workbench.css";

export const metadata: Metadata = {
  title: `Staff workbench – ${brand.businessName}`,
  robots: { index: false, follow: false },
};

export default function WorkbenchPage() {
  return <WorkflowWorkbench />;
}
