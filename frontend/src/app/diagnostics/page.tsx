import type { Metadata } from "next";
import { DiagnosticsWorkspace } from "@/components/DiagnosticsWorkspace";
import "@/components/owner-workspace.css";

export const metadata: Metadata = { title: "Connection diagnostics · Administration", robots: { index: false, follow: false } };
export default function DiagnosticsPage() { return <DiagnosticsWorkspace />; }
