import type { Metadata } from "next";
import { GettingStarted } from "@/components/GettingStarted";

export const metadata: Metadata = { title: "Getting started · Heard Yes", robots: { index: false, follow: false } };
export default function GettingStartedPage() { return <GettingStarted />; }
