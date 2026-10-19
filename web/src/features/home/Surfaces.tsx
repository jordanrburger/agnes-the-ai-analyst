import { Badge, Card, Link } from '@keboola/design'
import type { ReactNode } from 'react'
import { CodeBlock, ExpandableImage } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { Code, Eyebrow, Keys, SectionHead } from './parts'

function Surface({
  title,
  badge,
  what,
  eyebrow,
  steps,
  extra,
  foot,
}: {
  title: string
  badge?: string
  what: ReactNode
  eyebrow: string
  steps: ReactNode[]
  extra?: ReactNode
  foot: ReactNode
}) {
  return (
    <Card bordered padding="medium" className="tw:flex tw:min-w-0 tw:flex-col tw:gap-3">
      <h3 className="tw:m-0 tw:flex tw:items-center tw:gap-2 tw:text-base tw:font-semibold">
        {title}
        {badge ? <Badge>{badge}</Badge> : null}
      </h3>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{what}</p>
      {extra}
      <div className="tw:flex tw:flex-col tw:gap-1">
        <Eyebrow>{eyebrow}</Eyebrow>
        <ol className="tw:m-0 tw:flex tw:flex-col tw:gap-1 tw:pl-5 tw:text-sm">
          {steps.map((step, index) => (
            <li key={index}>{step}</li>
          ))}
        </ol>
      </div>
      <p className="tw:m-0 tw:mt-auto tw:text-sm tw:text-muted-foreground">{foot}</p>
    </Card>
  )
}

export function Surfaces({
  brandShort,
  workspaceDir,
  launcher,
}: {
  brandShort: string
  workspaceDir: string
  launcher: string
}) {
  return (
    <section id="where-you-can-use-it" className="tw:flex tw:flex-col tw:gap-6">
      <SectionHead
        eyebrow="Where you can use it"
        title="Four places, one workspace"
        lede="Same plugins, same data access, same credentials — pick whichever fits the moment. VS Code is the most comfortable for most people; the others are useful when the situation calls for it."
      />
      <div className="tw:grid tw:gap-4 tw:md:grid-cols-2">
        <Surface
          title="VS Code"
          badge="Recommended"
          what={`The best place to live in ${brandShort}. Multi-panel layout, built-in file editor, diff viewer, and a terminal Claude runs in — all in one window. Easier than a bare terminal for most people.`}
          extra={
            <ExpandableImage
              src="/static/img/vscode-layout.png"
              alt="VS Code with terminal-centric layout"
              title="Recommended VS Code layout"
              loading="lazy"
              className="tw:h-auto tw:max-w-full"
            />
          }
          eyebrow="Daily use"
          steps={[
            <>
              Open VS Code → <strong>File → Open Folder</strong> → select your{' '}
              <Code>~/{workspaceDir}</Code> folder.
            </>,
            <>
              Open terminal: <Keys keys={['⌘', '`']} /> (macOS) or <Keys keys={['Ctrl', '`']} />{' '}
              (Windows).
            </>,
            <>
              Right-click the terminal tab → <em>"Move Terminal into Editor Area"</em>. Split with{' '}
              <Keys keys={['⌘', '\\']} /> — one panel for the conversation, one for diffs.
            </>,
            <>
              Type <Code>{launcher}</Code> (or <Code>claude</Code>). The welcome menu fires — pick a
              project or describe what you want.
            </>,
          ]}
          foot={
            <>
              <strong>Full step-by-step guide:</strong>{' '}
              <AppLink href="/setup-advanced#vscode">Open VS Code setup guide →</AppLink>
            </>
          }
        />
        <Surface
          title="Terminal"
          what="Quick access — when you don't want a whole IDE open. Same Claude, same plugins, just bare. Best for short questions and one-off scripts."
          eyebrow="Quick access"
          steps={[
            <>
              Open <strong>Terminal</strong> (macOS: <Keys keys={['⌘', 'Space']} />, type{' '}
              <em>Terminal</em>) or <strong>PowerShell</strong> (Windows: <Keys keys={['⊞']} />,
              type <em>PowerShell</em>).
            </>,
            <>
              Go to your folder: <Code>cd ~/{workspaceDir}</Code>
            </>,
            <>
              Type <Code>claude</Code> (or <Code>{launcher}</Code>) and hit Enter.
            </>,
            <>Welcome menu fires — same as in VS Code.</>,
          ]}
          extra={
            <CodeBlock
              label="Welcome menu"
              code={`2026-05-20\n\nWhat would you like to do?\n\n  [1] Talk to ${brandShort} — workspace questions\n  [2] New project — scaffold a new project\n  [3] Switch to recent project:\n      a. RevenueAnalysis (2 hours ago)\n      b. WeeklyReview (1 day ago)\n      c. Onboarding (3 days ago)\n  [4] Browse full registry`}
            />
          }
          foot={
            <>
              <strong>Best for:</strong> quick questions, scripts, when you already have a terminal
              open from something else.
            </>
          }
        />
        <Surface
          title="Claude Code (Desktop app)"
          what={
            <>
              The Claude Code agent running inside the Claude Desktop app instead of in a terminal.
              You point it at your <Code>{workspaceDir}</Code> folder and work from there with a
              native UI for diffs, file tree, and chat.
            </>
          }
          eyebrow="Connect it"
          steps={[
            <>
              Install Claude Desktop from{' '}
              <Link href="https://claude.ai/download">claude.ai/download</Link>.
            </>,
            <>Sign in with the same account you use for Claude Code.</>,
            <>
              Open the <Code>{workspaceDir}</Code> folder in your home directory in Claude Code (
              <strong>File → Open Folder</strong>).
            </>,
            <>
              Everything in the workspace — plugins, skills, data packages, memory — is available
              there automatically.
            </>,
          ]}
          foot={
            <>
              <strong>Best for:</strong> people who prefer a native UI to a terminal. Same Claude
              Code engine, same workspace.
            </>
          }
        />
        <Surface
          title="Cowork (claude.ai)"
          what={
            <>
              Claude Cowork — the collaborative workspace on{' '}
              <Link href="https://claude.ai/">claude.ai</Link>. Upload {brandShort}'s plugins one at
              a time and use their skills, agents &amp; commands right in Cowork.
            </>
          }
          eyebrow="Connect it"
          steps={[
            <>
              <AppLink href="/how-it-works#connect">Take {brandShort} to your tools</AppLink> —
              connect your AI agent via the connector URL or grab a single plugin package.
            </>,
            <>
              In Claude Desktop → Cowork, open <strong>Customize</strong>.
            </>,
            <>
              Under <strong>Personal plugins</strong> click <strong>+</strong> →{' '}
              <strong>Create plugin</strong> → <strong>Upload plugin</strong>, and choose the{' '}
              <Code>.zip</Code>. <strong>One package per zip</strong> — repeat for each.
            </>,
          ]}
          foot={
            <>
              <strong>Best for:</strong> using curated skills, agents &amp; commands on claude.ai.
              Data packages and script-backed execution stay in Claude Code.{' '}
              <AppLink href="/how-it-works#connect">Take {brandShort} to your tools →</AppLink>
            </>
          }
        />
      </div>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        For the deepest integration, create every project under{' '}
        <Code>~/{workspaceDir}/Projects/</Code> — existing or new. The bundled plugin keeps each
        project in sync with the central catalog automatically, and the session-analysis loop is
        scoped to that root. Anything outside <Code>{workspaceDir}/</Code> is invisible to the
        platform.
      </p>
    </section>
  )
}
