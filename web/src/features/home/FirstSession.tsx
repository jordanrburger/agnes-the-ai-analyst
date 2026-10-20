import type { ReactNode } from 'react'
import { Callout, Code, Keys, SectionHead, StepMarker, Terminal } from './parts'

function Beat({
  number,
  title,
  children,
}: {
  number: number
  title: ReactNode
  children: ReactNode
}) {
  return (
    <div className="tw:flex tw:gap-4">
      <StepMarker number={number} />
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-3 tw:text-sm">
        <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">{title}</h3>
        {children}
      </div>
    </div>
  )
}

function Annotation({ children }: { children: ReactNode }) {
  return <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{children}</p>
}

export function FirstSession({
  brandShort,
  workspaceDir,
  launcher,
}: {
  brandShort: string
  workspaceDir: string
  launcher: string
}) {
  const claudeTitle = `claude — ${brandShort}`
  return (
    <section id="first-session" className="tw:flex tw:flex-col tw:gap-6">
      <SectionHead
        eyebrow="Your first session"
        title={`What happens when you launch ${brandShort}`}
        lede="A real session, end-to-end. You'll see exactly what appears on screen and what to type at each step. No prior terminal experience needed."
      />
      <Callout>
        The whole loop is <strong>five beats</strong>: launch → pick a project → Claude loads its
        memory → ask anything → close when done. Every part of {brandShort} — plugins, data
        packages, skills, shared memory — quietly does its job inside this loop. You don't have to
        manage them.
      </Callout>

      <Beat number={1} title="Launch your workspace">
        <p className="tw:m-0">
          <strong>Open a terminal</strong> — in VS Code, press <Keys keys={['⌘', '`']} /> (Mac) or{' '}
          <Keys keys={['Ctrl', '`']} /> (Windows). On macOS you can also open the standalone
          Terminal app from Spotlight.
        </p>
        <p className="tw:m-0">
          <strong>Type one word</strong> — <Code>{launcher}</Code> — and hit Enter.
        </p>
        <Terminal title={`~/${workspaceDir} — zsh`} text={`$ ${launcher}`} />
        <Annotation>
          That single word jumps into your <Code>~/{workspaceDir}</Code> folder <em>and</em>{' '}
          launches Claude in one go — same on day 1 as day 100. No <Code>cd</Code>, no flags, no
          setup to remember. (The shortcut is created automatically by <Code>agnes init</Code>.)
        </Annotation>
      </Beat>

      <Beat number={2} title={`${brandShort} greets you with today's menu`}>
        <p className="tw:m-0">
          Claude reads your recent activity and shows the five projects you've touched most
          recently. Your screen looks something like this:
        </p>
        <Terminal
          title={claudeTitle}
          text={`2026-05-20

What would you like to do?

  [1] Talk to ${brandShort} — workspace questions, setup, admin
  [2] New project — scaffold a new project
  [3] Switch to recent project:
      a. RevenueAnalysis            (2 hours ago)
      b. WeeklyReview               (today)
      c. Onboarding                 (1 day ago)
      d. OpsDb                      (4 days ago)
      e. HRHandShake                (5 days ago)
  [4] Switch to another project — browse the full registry
>`}
        />
        <Annotation>
          The recent-projects list updates every session based on what you actually worked on. Pick
          a code (like <Code>3a</Code>) or just type free text — <em>"open the news project"</em> or{' '}
          <em>"keep working on the marketing plan"</em> work the same way. Claude figures out the
          intent.
        </Annotation>
      </Beat>

      <Beat number={3} title="Pick a project — Claude loads its memory">
        <p className="tw:m-0">
          Type your choice and hit Enter. Claude switches into that project's folder, reads its{' '}
          <Code>CLAUDE.md</Code> (the project's living briefing doc), checks for new inputs you've
          dropped in, and tells you the state of play.
        </p>
        <Terminal
          title={claudeTitle}
          text={`> 3a

Switched to RevenueAnalysis — quarterly revenue
review program.

Loaded: CLAUDE.md, 8 knowledge files, 4 active decisions
Last session: yesterday, 4:12 PM — "Q1 close review"

One unprocessed input detected:
  inputs/Q1_close_DRAFT.pdf (3.4 MB)

Want me to process it into knowledge/ now?
>`}
        />
        <Annotation>
          Claude now has full project context loaded — past decisions, key numbers, ongoing work,
          who's involved. You don't have to re-explain anything every session. New files in{' '}
          <Code>inputs/</Code> are auto-detected so nothing gets forgotten on your hard drive.
        </Annotation>
      </Beat>

      <Beat number={4} title="Ask anything — Claude is now scoped to that project">
        <p className="tw:m-0">
          Plain English. No commands to memorise. Claude pulls from the project's files, your
          registered data packages, installed plugins, and the team's shared memory — quoting exact
          sources as it goes.
        </p>
        <Terminal
          title={claudeTitle}
          text={`> what's the latest on the Q1 close? Give me the
  headline numbers and the open risks.

Reading knowledge/q1-close-input.md…
Reading temp/v4/close.md…

Q1 close summary — v4, Apr 2026

• Revenue: $124.3M → $131.0M (+5.4% QoQ)
• Gross margin: 62.1% → 63.4%
• 4 markets above plan, 2 below
• Customer churn flat at 6.1%

Open risks

• FX hedging assumption is 6 weeks old — needs refresh
• No DRI yet on the EMEA segmentation prerequisite
• Q2 forecast model still in review

Want me to draft a 1-page brief, or dig into one of these?
>`}
        />
        <Annotation>
          <strong>Cited sources are clickable paths</strong> — tap to open the actual file in your
          editor. If Claude needs data from a remote system, your registered plugins kick in
          silently. No copy-pasting between tabs.
        </Annotation>
      </Beat>

      <Beat number={5} title="When you're done, just close — everything's saved">
        <p className="tw:m-0">
          Type <Code>/exit</Code> or close the terminal window. {brandShort} saves the session,
          captures any new knowledge into the project's memory, and puts today's project at the top
          of tomorrow's menu.
        </p>
        <Terminal
          title={claudeTitle}
          text={`> /exit

Session saved — 12 prompts, 4 files referenced.
RevenueAnalysis will appear as "today" in your menu tomorrow.

See you next time.
$`}
        />
        <Annotation>
          Nothing to clean up, no "save your work" prompt, no version to remember. Next time you
          type <Code>{launcher}</Code>, this project is right at the top of the recent list — and
          Claude remembers every decision, file, and follow-up from today.
        </Annotation>
        <Annotation>
          <strong>What leaves your machine.</strong> Session telemetry — prompts, tool calls, and
          tool responses — flows back to the central catalog so the team can analyze failure
          patterns. Raw data rows you query locally stay on your machine; only the prompt/response
          transcript travels. Need a session off the record? Type <Code>/agnes-private</Code> in
          Claude Code: the session is not uploaded, and a copy already uploaded is deleted. Live
          telemetry, when it is turned on for your computer, is not stopped by it.
        </Annotation>
      </Beat>

      <Callout title="That's the whole loop.">
        One word to launch — pick a project — ask — close. Everything else (plugins, data packages,
        skills, shared memory) is Claude doing more for you inside the same five-beat rhythm. You
        learn it once on day 1 and never re-learn it.
      </Callout>
    </section>
  )
}
