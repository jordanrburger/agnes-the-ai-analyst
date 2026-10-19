import { Button, ButtonInline, Collapsible, copyToClipboard } from '@keboola/design'
import { useId, useState, type ReactNode } from 'react'
import { errorDetail } from '../../api/errors'
import { CodeBlock, ConfirmAction, CopyValue, DialogShell, Note, StateView } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import type { HomeApi } from './api'
import { ClaudeCodeInstall } from './ClaudeCodeInstall'
import { Callout, Code, Keys, OsCommand, OsTabs, SectionHead, StepMarker, useOs } from './parts'

const MASK = '••••••••••••••••••••'
const AUTO_FLAGS =
  'claude --permission-mode auto --allowedTools "Bash(agnes:*)" "Bash(agnes *)" "Bash(uv tool install:*)"'

function tokenCommand(os: 'unix' | 'windows', token: string, launch: boolean) {
  if (os === 'unix') {
    const save = `umask 077 && mkdir -p ~/.agnes && printf '%s' '${token}' > ~/.agnes/token`
    return launch ? `${save} && ${AUTO_FLAGS}` : save
  }
  const save = `New-Item -ItemType Directory -Force "$HOME\\.agnes" | Out-Null; [IO.File]::WriteAllText("$HOME\\.agnes\\token", '${token}')`
  return launch ? `${save}; if ($?) { ${AUTO_FLAGS} }` : save
}

function tokenName() {
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `Claude Code — ${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}`
}

export interface ManualSetupProps {
  client: HomeApi
  brandShort: string
  workspaceDir: string
  automode: boolean
  setupScript: string
  onMarkOnboarded: () => Promise<void>
}

export function ManualSetup({
  client,
  brandShort,
  workspaceDir,
  automode,
  setupScript,
  onMarkOnboarded,
}: ManualSetupProps) {
  const [confirmClose, setConfirmClose] = useState(false)
  const [marking, setMarking] = useState(false)
  const [markError, setMarkError] = useState<string | null>(null)

  const mark = async () => {
    setMarking(true)
    setMarkError(null)
    try {
      await onMarkOnboarded()
    } catch (err) {
      setMarkError(`Couldn't mark you as onboarded: ${errorDetail(err)}. Try again.`)
      setMarking(false)
    }
  }

  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <Button type="button" variant="secondary" className="tw:self-start">
          Manual setup (step-by-step)
        </Button>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <div className="tw:mt-5 tw:flex tw:flex-col tw:gap-6">
          <div className="tw:flex tw:items-start tw:justify-between tw:gap-4">
            <SectionHead
              eyebrow="First time here"
              title={`Set up ${brandShort} on your machine`}
              lede={
                <>
                  ~15 minutes, one time. You'll install one CLI tool, pick a folder, and paste a
                  script we generate for you. After that you have a working AI workspace that knows
                  your team's data. Everything lives in <Code>~/{workspaceDir}</Code> and can be
                  removed in one command.
                </>
              }
            />
            <Button
              type="button"
              variant="invisible"
              size="small"
              onClick={() => setConfirmClose(true)}
            >
              I'm already set up
            </Button>
          </div>
          <div className="tw:flex tw:flex-wrap tw:gap-2 tw:text-xs tw:text-muted-foreground">
            <span className="tw:font-semibold tw:text-foreground">5 steps</span>
            <span>· ~15 min total</span>
            <span>· One-time setup</span>
            <span>· Reversible — remove with one command</span>
          </div>

          <Step number={1} title="Install Claude Code on your computer">
            <p className="tw:m-0">
              Claude Code is the CLI tool that runs Claude on your machine. {brandShort} plugs into
              it. <strong>~3 min.</strong>
            </p>
            <ClaudeCodeInstall />
            <Callout title="Don't have a terminal open yet?">
              On macOS, press <Keys keys={['⌘', 'Space']} />, type <em>Terminal</em>, hit Enter. On
              Windows, press the <Keys keys={['⊞']} /> key, type <em>PowerShell</em>, hit Enter.
            </Callout>
          </Step>

          <Step number={2} title={`Pick a folder for ${brandShort}`}>
            <p className="tw:m-0">
              This is where {brandShort} — and all your AI projects — will live.{' '}
              <strong>~1 min.</strong>
            </p>
            <Callout title="My recommendation: your home folder.">
              <Code>~/{workspaceDir}</Code> on macOS and Linux,{' '}
              <Code>%USERPROFILE%\{workspaceDir}</Code> on Windows — the same folder the setup
              prompt above uses. Desktop and Documents are often cloud-synced, and this workspace
              holds company data. The install works anywhere you choose.
            </Callout>
            <OsCommand
              unix={`mkdir -p ~/${workspaceDir} && cd ~/${workspaceDir}`}
              windows={`New-Item -ItemType Directory -Force -Path "$HOME\\${workspaceDir}" | Out-Null; Set-Location "$HOME\\${workspaceDir}"`}
            />
            <Callout title="What does mkdir -p do?">
              It creates a folder. The <Code>-p</Code> just means "don't complain if it already
              exists." After this command, you have an empty folder called{' '}
              <Code>{workspaceDir}</Code> in your home directory. You can verify by opening
              Finder/Explorer and looking there — it'll be there.
            </Callout>
          </Step>

          <Step number={3} title="Open a terminal inside that folder">
            <p className="tw:m-0">
              The terminal is how you tell Claude what to do. You need to "be in" the{' '}
              <Code>{workspaceDir}</Code> folder before you launch Claude. <strong>~1 min.</strong>
            </p>
            <Callout title="Two ways to get there. Pick whichever feels easier.">
              <ol className="tw:m-0 tw:mt-1 tw:pl-5">
                <li>
                  <strong>Drag-and-drop (easy).</strong> Open Terminal. Type <Code>cd</Code>{' '}
                  followed by a space. Then drag the <Code>{workspaceDir}</Code> folder from your
                  file browser right onto the Terminal window — it pastes the path for you. Hit
                  Enter.
                </li>
                <li>
                  <strong>Type the path (faster).</strong> See the command below.
                </li>
              </ol>
            </Callout>
            <OsCommand
              unix={`cd ~/${workspaceDir}`}
              windows={`Set-Location "$HOME\\${workspaceDir}"`}
            />
            <Callout title="What does cd mean?">
              "Change directory" — like double-clicking into a folder, but in the terminal. After
              this command, every command you type happens <em>inside</em> the{' '}
              <Code>{workspaceDir}</Code> folder.
            </Callout>
            <CodeBlock label="Terminal output" code={`$ pwd\n/Users/yourname/${workspaceDir}`} />
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              (Optional: run <Code>pwd</Code> to print the path you're currently in. If it ends in{' '}
              <Code>/{workspaceDir}</Code>, you're in the right place.)
            </p>
          </Step>

          <TokenStep client={client} automode={automode} />

          <ScriptStep
            brandShort={brandShort}
            workspaceDir={workspaceDir}
            automode={automode}
            setupScript={setupScript}
          />

          <div role="status" aria-live="polite">
            <Note
              tone="neutral"
              action={{
                label: marking ? 'Marking…' : 'Already set up? Mark me as onboarded →',
                onClick: mark,
              }}
            >
              Waiting for your first <Code>agnes pull</Code> — this page updates on its own when{' '}
              <Code>agnes onboard</Code> finishes.
            </Note>
          </div>
          {markError ? <StateView state="failed" message={markError} /> : null}
        </div>
      </Collapsible.Content>
      <ConfirmAction
        open={confirmClose}
        title="Mark yourself as onboarded?"
        body="Are you already onboarded? This marks your account as onboarded and hides the setup steps. You can revert later with “Mark me as offboarded”."
        confirmLabel="Mark me as onboarded"
        busyLabel="Marking…"
        busy={marking}
        tone="primary"
        onCancel={() => setConfirmClose(false)}
        onConfirm={mark}
      />
    </Collapsible>
  )
}

function Step({ number, title, children }: { number: number; title: string; children: ReactNode }) {
  return (
    <section className="tw:flex tw:gap-4">
      <StepMarker number={number} />
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-3 tw:text-sm">
        <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">
          <span className="tw:sr-only">Step {number}: </span>
          {title}
        </h3>
        {children}
      </div>
    </section>
  )
}

function TokenStep({ client, automode }: { client: HomeApi; automode: boolean }) {
  const { os } = useOs()
  const label = automode
    ? 'Copy launch command (includes your login)'
    : 'Copy save-token command (includes your login)'

  return (
    <Step
      number={4}
      title={automode ? "Launch Claude — we'll hand it your login first" : 'Save your login token'}
    >
      <p className="tw:m-0">
        {automode ? (
          <>
            One click copies a single line: it saves your login token to a file on this computer,
            then starts Claude. Paste it into your <strong>terminal</strong> and press Enter. If you
            skipped the sign-in in step 1, the first launch opens the one-time browser sign-in now.
          </>
        ) : (
          <>
            One click copies a single line: it saves your login token to a file on this computer.
            Paste it into your <strong>terminal</strong> and press Enter, then start Claude yourself
            with <Code>claude</Code>.
          </>
        )}
      </p>
      <OsTabs />
      <CodeBlock
        label="Command preview, login token masked"
        code={tokenCommand(os, MASK, automode)}
      />
      <CopyValue
        key={os}
        label={label}
        pendingLabel="Generating token…"
        copiedLabel="Copied! Paste into your terminal"
        obtain={async () => tokenCommand(os, await client.mintLoginToken(tokenName()), automode)}
        obtainFailedText="Couldn't generate your login token. Try again."
        copyFailedText="Your browser blocked the clipboard. Copy again, or reveal the command once and copy it yourself."
        revealLabel="Reveal the command once so I can copy it manually"
        revealTitle="Copy the command"
        revealHint="Paste it into your terminal, not the Claude Code chat — the chat would record the token."
      />
      <span className="tw:text-xs tw:text-muted-foreground">
        Valid 90 days · lands in your clipboard only · we never show it on screen
      </span>
      <Callout title="Why a file and not the chat?">
        Your login token stays on your own machine. Claude reads it from the file when it needs it —
        it never appears in the conversation.
      </Callout>
      {automode ? (
        <>
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Session-scoped — drops on next plain <Code>claude</Code>. Auto mode auto-approves
            actions its classifier judges safe (file edits and safe Bash commands); it is{' '}
            <em>not</em> a blanket skip, so Claude may still pause for a Yes/No on a command it
            considers risky. The <Code>--allowedTools</Code> part pre-approves the{' '}
            <Code>agnes</Code> CLI's own commands (<Code>agnes init</Code>,{' '}
            <Code>agnes refresh-marketplace</Code>, …) so the classifier never pauses on them — and{' '}
            <Code>agnes init</Code> writes the same allow-rules into the workspace's{' '}
            <Code>.claude/settings.json</Code>, so later plain <Code>claude</Code> sessions stay
            covered. Prefer to review each command? Run plain <Code>claude</Code> and press{' '}
            <strong>Shift + Tab</strong> to cycle on <strong>auto-accept edits</strong> (default →
            auto-accept edits → plan mode; footer shows <Code>⏵⏵</Code>). That covers file edits
            only, not Bash — expect ~20 prompt clicks during the next step.
          </p>
          <CodeBlock
            label="Claude Code"
            code={'Welcome to Claude Code!\n\nWhat can I help you with?\n>'}
          />
          <p className="tw:m-0">
            When you see the <Code>&gt;</Code> prompt, you're ready for the next step. See a{' '}
            <strong>"command not found"</strong> error instead (on Windows,{' '}
            <strong>"is not recognized as the name of a cmdlet"</strong>)? Claude Code isn't
            reachable from this terminal — reopen the terminal (or run step 1), then paste this
            command again.
          </p>
        </>
      ) : null}
    </Step>
  )
}

function ScriptStep({
  brandShort,
  workspaceDir,
  automode,
  setupScript,
}: {
  brandShort: string
  workspaceDir: string
  automode: boolean
  setupScript: string
}) {
  const [copied, setCopied] = useState(false)
  const [guideOpen, setGuideOpen] = useState(false)
  const [fallback, setFallback] = useState<string | null>(null)

  const run = async () => {
    try {
      await copyToClipboard(setupScript)
      setCopied(true)
      setGuideOpen(true)
    } catch {
      setFallback(setupScript)
    }
  }

  return (
    <Step number={5} title="Get the install script and paste it into Claude">
      <p className="tw:m-0">
        Unchanged — except the script no longer carries your token. Click the button below.{' '}
        {brandShort} copies the install script to your clipboard. Then paste it into the Claude
        prompt{automode ? ' from Step 4' : ''} (<Keys keys={['⌘', 'V']} /> on macOS,{' '}
        <Keys keys={['Ctrl', 'V']} /> on Windows) and hit Enter. The script installs ~20 things (the
        marketplace, your team's plugins, data package definitions, hooks that keep everything in
        sync) into <Code>~/{workspaceDir}</Code>. <strong>~30 sec to copy; ~5 min to run.</strong>
      </p>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
        <Button type="button" onClick={run}>
          {copied ? 'Copied! Paste into Claude Code' : 'Copy install script to clipboard'}
        </Button>
        <span className="tw:text-xs tw:text-muted-foreground">
          No token inside — safe to re-copy any time
        </span>
      </div>
      <Collapsible>
        <Collapsible.Trigger asChild>
          <ButtonInline>Or paste manually (preview the script)</ButtonInline>
        </Collapsible.Trigger>
        <Collapsible.Content>
          <div className="tw:mt-2 tw:flex tw:flex-col tw:gap-2">
            <CodeBlock label="Install script" code={setupScript} />
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
              The preview above is the exact text the button copies — nothing is substituted at
              click time. Don't create <Code>~/{workspaceDir}/Projects/</Code> manually — the
              bundled plugin offers to set it up after install.
            </p>
          </div>
        </Collapsible.Content>
      </Collapsible>
      <Callout title="You're done when">
        the script finishes. This page switches to the installed view on its own once{' '}
        <Code>agnes onboard</Code> reports success.
      </Callout>
      <Callout title="The install bundled a curated security allowlist — review it before going further.">
        {brandShort}'s setup script installed a reviewed <Code>~/.claude/settings.local.json</Code>{' '}
        for you, with sensible defaults: read freely, run common dev tools, gate destructive ops.
        Open the file (<Code>open ~/.claude/settings.local.json</Code> on macOS, or in VS Code) and
        skim what's allowed and what's gated. Add or remove rules as you learn what you trust.{' '}
        <AppLink href="/setup-advanced#yolo">More on the allowlist →</AppLink>
      </Callout>
      <DialogShell
        open={guideOpen}
        title="Setup script copied to clipboard"
        onDismiss={() => setGuideOpen(false)}
        actions={
          <Button type="button" onClick={() => setGuideOpen(false)}>
            Got it
          </Button>
        }
      >
        <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
          <p className="tw:m-0">Now paste it into Claude Code on your machine — three steps:</p>
          <ol className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:pl-5">
            <li>
              <strong>Open a terminal.</strong> macOS: <Keys keys={['⌘', 'Space']} />, type
              "Terminal". Windows: <Keys keys={['Win', 'R']} />, type <Code>powershell</Code>.
              Linux: <Keys keys={['Ctrl', 'Alt', 'T']} />.
            </li>
            <li>
              <strong>Start Claude Code.</strong> Type <Code>claude</Code> and press{' '}
              <Keys keys={['Enter']} />. You'll see a prompt waiting for input.
            </li>
            <li>
              <strong>Paste &amp; press Enter.</strong> macOS: <Keys keys={['⌘', 'V']} />.
              Windows/Linux: <Keys keys={['Ctrl', 'Shift', 'V']} />. Claude runs the setup and tells
              you when it's done.
            </li>
          </ol>
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            No login token in this script — Step 4 already saved that to a file on your machine.
          </p>
        </div>
      </DialogShell>
      <RevealDialog text={fallback} pasteTarget="Claude Code" onClose={() => setFallback(null)} />
    </Step>
  )
}

function RevealDialog({
  text,
  pasteTarget,
  onClose,
}: {
  text: string | null
  pasteTarget: string
  onClose: () => void
}) {
  const id = useId()
  const selectAll = () => {
    const node = document.getElementById(id)
    const selection = window.getSelection()
    if (!node || !selection) return
    const range = document.createRange()
    range.selectNodeContents(node)
    selection.removeAllRanges()
    selection.addRange(range)
  }
  return (
    <DialogShell
      open={text !== null}
      title="Copy it manually"
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Close
          </Button>
          <Button type="button" onClick={selectAll}>
            Select all
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
        <p className="tw:m-0">
          Your browser blocked the clipboard. Select the text below, copy it and paste it into{' '}
          {pasteTarget}.
        </p>
        <CodeBlock id={id} label="Text to copy" code={text ?? ''} />
      </div>
    </DialogShell>
  )
}
