"use client";

import Link from "next/link";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { Icon } from "@/components/Icon";

const STEPS = [
  { href: "/admin", title: "Tell us about your business", description: "Add public details, choose what your assistant helps with and preview its welcome.", action: "Set up your business", icon: "pin" },
  { href: "/booking", title: "Set your bookable hours", description: "Set appointment lengths, hours and days off in the local schedule. Connected vendor schedules stay in their own system.", action: "Set booking rules", icon: "calendar" },
  { href: "/team", title: "Bring your team on board", description: "Give each staff member their own access and the role they need for daily work.", action: "Manage team access", icon: "plus" },
] satisfies { href: string; title: string; description: string; action: string; icon: "pin" | "calendar" | "plus" }[];

export function GettingStarted() {
  return <WorkspaceShell page="getting-started"><main className="getting-started-main">
    <section className="getting-started-hero" aria-labelledby="getting-started-title">
      <div><p className="eyebrow">WELCOME TO YOUR WORKSPACE</p><h1 id="getting-started-title">A helpful front desk.<br /><span>A clear place to start.</span></h1>
        <p>Introduce your business, make time available and bring in your team. Then try a conversation from your caller’s point of view.</p>
        <Link href="/admin" className="dashboard-action-link dashboard-action-link--primary" prefetch={false}>Start business setup <Icon name="arrow" /></Link>
      </div>
      <aside className="getting-started-preparation" aria-label="Before you begin"><span className="workspace-feature-icon"><Icon name="shield" /></span>
        <h2>Before you begin</h2><ul><li>Your personal admin credential</li><li>Public contact details and business hours</li><li>The services your front desk should help with</li></ul>
        <p>No credential yet? <a href="#access">Find out how to get access</a>.</p>
      </aside>
    </section>
    <section className="getting-started-steps" aria-labelledby="setup-journey-title"><div className="workspace-section-heading"><div><p className="eyebrow">YOUR SETUP PATH</p><h2 id="setup-journey-title">Three steps to make it yours</h2></div><span>For business administrators</span></div>
      <ol>{STEPS.map((step, index) => <li key={step.href} className="getting-started-card"><div className="getting-started-card-top"><span className="workspace-feature-icon"><Icon name={step.icon} /></span><span className="getting-started-number">0{index + 1}</span></div>
        <h3>{step.title}</h3><p>{step.description}</p><Link href={step.href} prefetch={false}>{step.action}<Icon name="arrow" /></Link>
      </li>)}</ol>
    </section>
    <section className="getting-started-test" aria-labelledby="test-caller-title"><span className="workspace-feature-icon"><Icon name="chat" /></span><div><p className="eyebrow">THEN, TRY IT YOURSELF</p><h2 id="test-caller-title">See what your callers will experience.</h2><p>Start a new conversation after saving setup. Ask a question, try a booking and check the confirmation before saying yes. Use fictional details in a demo.</p></div>
      <Link href="/client" prefetch={false} className="dashboard-action-link">Try caller view <Icon name="arrow" /></Link>
    </section>
    <section className="getting-started-bottom"><div className="getting-started-access" id="access"><p className="eyebrow">ACCESS &amp; SIGN-IN</p><h2>Use your own personal credential.</h2>
      <p>Ask the person who runs this installation to enroll you. An administrator uses <strong>Team access</strong> to add staff and securely share each one-time credential. There is no default admin password or public sign-up.</p>
      <details><summary>Creating the first administrator?</summary><p>Your server operator runs this from the configured backend directory, after the application has started successfully:</p>
        <pre><code>uv run --locked python -m app.workflows.cli add-user --id owner-admin --role admin</code></pre>
        <p>The operator must use the same business and database as the running application. Store the resulting credential securely. Provider API keys and shared operator tokens do not replace a personal admin credential.</p></details>
      <p className="getting-started-security"><Icon name="shield" />For your privacy, moving to another staff page clears the credential from the page you leave.</p>
    </div><aside className="getting-started-daily"><p className="eyebrow">ALREADY SET UP?</p><h2>Pick up your daily work.</h2>
      <Link href="/overview" prefetch={false}><span><strong>Overview</strong><small>See what needs attention.</small></span><Icon name="arrow" /></Link>
      <Link href="/staff" prefetch={false}><span><strong>Callbacks</strong><small>Take ownership and follow up.</small></span><Icon name="arrow" /></Link>
      <Link href="/workbench" prefetch={false}><span><strong>Request review</strong><small>Review requests and outcomes.</small></span><Icon name="arrow" /></Link>
      <p>Demo mode uses scripted replies. Real AI, voice and external connections need server configuration. <Link href="/diagnostics" prefetch={false}>Check connections and diagnostics</Link>.</p>
    </aside></section>
  </main></WorkspaceShell>;
}
