import type { Metadata } from "next";
import { TeamWorkspace } from "@/components/TeamWorkspace";
import "@/components/owner-workspace.css";

export const metadata: Metadata = { title: "Team access · Administration", robots: { index: false, follow: false } };
export default function TeamPage() { return <TeamWorkspace />; }
