"use client";

import { Icon } from "@/components/Icon";

export default function ErrorPage({
  retry,
}: {
  error: unknown;
  retry: () => void;
}) {
  return (
    <main className="recovery-page">
      <section className="recovery-card" role="alert">
        <span className="brand-mark">
          <Icon name="plus" />
        </span>
        <h1>Let’s try that again.</h1>
        <p>
          The front desk encountered an unexpected problem. You can reopen it
          below. You may need to start a new conversation; existing appointments
          won’t be cancelled.
        </p>
        <button className="primary-button" onClick={retry}>
          Reopen the front desk
          <Icon name="refresh" />
        </button>
      </section>
    </main>
  );
}
