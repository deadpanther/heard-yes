import type { Metadata } from "next";
import { StaffQueue } from "@/components/StaffQueue";
import { brand } from "@/lib/brand";
import './callbacks.css';

export const metadata: Metadata = {
  title: `Callback queue – ${brand.businessName} staff`,
  robots: { index: false, follow: false },
};

export default function StaffPage() {
  return <StaffQueue />;
}
