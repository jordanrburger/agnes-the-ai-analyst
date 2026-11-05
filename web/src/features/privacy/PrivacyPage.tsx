import { AppLink } from '../../patterns/AppLink'
import type { Bootstrap } from '../../bootstrap'

export function PrivacyPage({ instance }: { instance: Bootstrap['instance'] }) {
  const brand = instance.brand
  return (
    <main className="pv-page">
      <div className="pv-wrap">
        <p className="pv-eyebrow">Privacy</p>
        <h1 className="pv-title" id="pv-title">
          Where your data goes
        </h1>
        <p className="pv-lede">
          {brand} is self-hosted: this instance runs on infrastructure operated by{' '}
          <strong>{instance.name || 'the organization that deployed it'}</strong>. Your rows do not
          leave that infrastructure to reach a software vendor.
        </p>

        <div className="pv-card">
          <div className="pv-row">
            <span className="pv-mark" aria-hidden="true">
              ✓
            </span>
            <div>
              <strong>You only ever see what you're granted.</strong> Every request is checked
              against your groups — and an agent you build can never exceed your own access.
            </div>
          </div>
          <div className="pv-row">
            <span className="pv-mark" aria-hidden="true">
              ✓
            </span>
            <div>
              <strong>Query results stay local.</strong> With the CLI, data packages sync to your
              machine and analysis runs there.
            </div>
          </div>
          <div className="pv-row">
            <span className="pv-mark is-flow" aria-hidden="true">
              →
            </span>
            <div>
              <strong>Session transcripts are collected.</strong> A Claude Code or Codex session in
              your workspace folder is uploaded when it ends; when live telemetry is turned on for
              your computer, sessions are also sent while they run, from any folder. Prompts, tool
              calls and tool responses reach the catalog so your team can spot failure patterns and
              close knowledge gaps. Raw data rows you query locally do not travel.
            </div>
          </div>
          <div className="pv-row">
            <span className="pv-mark" aria-hidden="true">
              ✓
            </span>
            <div>
              <strong>You can keep a session private.</strong> Run{' '}
              <span className="pv-code">/agnes-private</span> in Claude Code (
              <span className="pv-code">agnes mark-private</span> in Codex): the session is not
              uploaded, a copy already uploaded is deleted, and live telemetry of it is kept without
              its content.
            </div>
          </div>
        </div>

        <section className="pv-note">
          <h2 className="pv-h2">Who is responsible for this data</h2>
          <p>
            This page describes what the {brand} software does with data. It is not a substitute for
            the data-protection policy of the organization running this instance — they decide what
            is collected here, how long it is kept, and who may see it. For questions about your
            personal data, or to exercise a right over it, contact that organization.
          </p>
          {instance.support?.length ? (
            <p>
              Support contact for this instance:{' '}
              {instance.support.map((part, index) =>
                part.href ? (
                  <AppLink key={index} href={part.href} rel="noopener noreferrer">
                    {part.text}
                  </AppLink>
                ) : (
                  <span key={index}>{part.text}</span>
                ),
              )}
            </p>
          ) : null}
        </section>
      </div>
    </main>
  )
}
