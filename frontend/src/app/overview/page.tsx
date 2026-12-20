import type { Metadata } from "next";
import { OwnerOverview } from "@/components/OwnerOverview";
import "@/components/owner-workspace.css";

export const metadata: Metadata = { title: "Needs attention · Staff overview", robots: { index: false, follow: false } };
export default function OverviewPage() { return <OwnerOverview />; }
