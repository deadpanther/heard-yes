import type { Metadata } from "next";
import { BookingWorkspace } from "@/components/BookingWorkspace";
import "@/components/bookingSettings.css";
import "@/components/owner-workspace.css";

export const metadata: Metadata = { title: "Bookable hours and services · Administration", robots: { index: false, follow: false } };
export default function BookingPage() { return <BookingWorkspace />; }
