import Link from "next/link";
import { Icon } from "@/components/Icon";

export default function NotFound() {
  return (
    <main className="recovery-page">
      <section className="recovery-card">
        <span className="eyebrow">PAGE NOT FOUND</span>
        <h1>Let’s get you back.</h1>
        <p>
          This page isn’t available. Your virtual front desk is ready to help
          with your appointments.
        </p>
        <Link className="primary-button" href="/">
          Back to the front desk
          <Icon name="arrow" />
        </Link>
      </section>
    </main>
  );
}
