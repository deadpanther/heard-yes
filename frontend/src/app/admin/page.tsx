import type { Metadata } from "next";
import { AgentConfigAdmin } from "@/components/AgentConfigAdmin";
import { brand } from "@/lib/brand";
import "./admin.css";

export const metadata: Metadata = { title: `Business setup – ${brand.businessName}`, robots: { index: false, follow: false } };

export default function AdminPage() {
  return <AgentConfigAdmin />;
}
