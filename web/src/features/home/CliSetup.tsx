import { Button, ButtonInline, Collapsible } from '@keboola/design'
import { useId, useState, type ReactNode } from 'react'
import { errorDetail } from '../../api/errors'
import { CodeBlock, ConfirmAction, CopyValue, DialogShell, Note, StateView } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { copyText } from '../../patterns/useCopy'
import type { HomeApi } from './api'
import { ClaudeCodeInstall } from './ClaudeCodeInstall'
import { Callout, Code, Keys, OsCommand, OsTabs, StepMarker, useOs } from './parts'

export const MASK = '••••••••••••••••••••'
const AUTO_FLAGS =
  'claude --permission-mode auto --allowedTools "Bash(agnes:*)" "Bash(agnes *)" "Bash(uv tool install:*)"'

export function tokenCommand(os: 'unix' | 'windows', token: string, launch: boolean) {
  if (os === 'unix') {
    const save = `umask 077 && mkdir -p ~/.agnes && printf '%s' '${token}' > ~/.agnes/token`
    return launch ? `${save} && ${AUTO_FLAGS}` : save
  }
  const save = `New-Item -ItemType Directory -Force "$HOME\\.agnes" | Out-Null; [IO.File]::WriteAllText("$HOME\\.agnes\\token", '${token}')`
  return launch ? `${save}; if ($?) { ${AUTO_FLAGS} }` : save
}

export function tokenName() {
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `Claude Code — ${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}`
}

export interface CliSetupProps {
  client: HomeApi
  brandShort: string
  workspaceDir: string
  automode: boolean
  setupScript: string
  cliProfileName: string
  onboarded: boolean
  onMarkOnboarded: () => Promise<void>
}

export function CliSetup({
  client,
  brandShort,
  workspaceDir,
  automode,
  setupScript,
  cliProfileName,
  onboarded,
  onMarkOnboarded,
}: CliSetupProps) {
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
    <div className="tw:flex tw:flex-col tw:gap-6">
      <p className="tw:m-0 tw:max-w-prose tw:text-sm tw:text-muted-foreground">
        Three steps, about five minutes: mostly copying two commands and pasting them in. Claude
        Code has to be on this computer first; if it isn't, start with the walkthrough below.
        Everything lives in <Code>~/{workspaceDir}</Code> and can be removed in one command.
      </p>

      <ClaudeCodePrerequisite brandShort={brandShort} workspaceDir={workspaceDir} />

      <TokenStep number={1} client={client} automode={automode} />

      <ScriptStep
        number={2}
        tokenStep={1}
        brandShort={brandShort}
        workspaceDir={workspaceDir}
        automode={automode}
        setupScript={setupScript}
        onboarded={onboarded}
      />

      <RestrictedInstall cliProfileName={cliProfileName} />

      <Step number={3} title="Check it worked">
        <p className="tw:m-0">
          When Claude says it has finished, type <Code>/exit</Code> to leave it — you are back at
          the terminal — then run:
        </p>
        <CopyValue label="Command" value="agnes catalog" />
        <Callout title="A list of your tables?">
          You're set up. Start Claude again with <Code>claude</Code> whenever you want to ask{' '}
          {brandShort} something.
        </Callout>
      </Step>

      {onboarded ? null : (
        <>
          <div role="status" aria-live="polite">
            <Note
              tone="neutral"
              action={{
                label: marking ? 'Marking…' : 'Already set up? Mark me as onboarded →',
                onClick: () => setConfirmClose(true),
              }}
            >
              Waiting for your first <Code>agnes pull</Code> — this page updates on its own when{' '}
              <Code>agnes onboard</Code> finishes.
            </Note>
          </div>
          {markError ? <StateView state="failed" message={markError} /> : null}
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
        </>
      )}
    </div>
  )
}

function ClaudeCodePrerequisite({
  brandShort,
  workspaceDir,
}: {
  brandShort: string
  workspaceDir: string
}) {
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline>Don't have Claude Code yet? Set it up first (adds ~5 min)</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <div className="tw:mt-4">
          <ClaudeCodeInstallGuide brandShort={brandShort} workspaceDir={workspaceDir} />
        </div>
      </Collapsible.Content>
    </Collapsible>
  )
}

export function ClaudeCodeInstallGuide({
  brandShort,
  workspaceDir,
}: {
  brandShort: string
  workspaceDir: string
}) {
  return (
<div className="tw:flex tw:flex-col tw:gap-4 tw:text-sm">
          <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">
            Install Claude Code
          </h3>
          <p className="tw:m-0">
            Claude Code is the app that runs Claude in your terminal — that is what {brandShort}{' '}
            plugs into. <strong>~3 min.</strong>
          </p>
          <ClaudeCodeInstall />
          <Callout title="No terminal open yet?">
            On macOS, press <Keys keys={['⌘', 'Space']} />, type <em>Terminal</em>, hit Enter. On
            Windows, press the <Keys keys={['⊞']} /> key, type <em>PowerShell</em>, hit Enter.
          </Callout>
          <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">Pick a folder</h3>
          <p className="tw:m-0">
            This is where {brandShort} — and all your AI projects — will live. Keep it in your home
            folder: Desktop and Documents are often cloud-synced, and this workspace holds company
            data. <strong>~1 min.</strong>
          </p>
          <OsCommand
            unix={`mkdir -p ~/${workspaceDir} && cd ~/${workspaceDir}`}
            windows={`New-Item -ItemType Directory -Force -Path "$HOME\\${workspaceDir}" | Out-Null; Set-Location "$HOME\\${workspaceDir}"`}
          />
          <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">
            Open a terminal in that folder
          </h3>
          <p className="tw:m-0">
            The <Code>cd</Code> above already put you there. Later, get back with the command below,
            or type <Code>cd</Code> and a space and drag the <Code>{workspaceDir}</Code> folder onto
            the terminal window.
          </p>
          <OsCommand
            unix={`cd ~/${workspaceDir}`}
            windows={`Set-Location "$HOME\\${workspaceDir}"`}
          />
          <Callout title="Claude Code is ready.">
            Leave this terminal open and carry on with step 1 below.
          </Callout>
        </div>
  )
}

function RestrictedInstall({ cliProfileName }: { cliProfileName: string }) {
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline>Or install the CLI by hand on a restricted machine</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <div className="tw:mt-3">
          <RestrictedInstallGuide cliProfileName={cliProfileName} />
        </div>
      </Collapsible.Content>
    </Collapsible>
  )
}

export function RestrictedInstallGuide({ cliProfileName }: { cliProfileName: string }) {
  const { os } = useOs()
  const origin = window.location.origin
  return (
<div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
          {os === 'unix' ? (
            <>
              <CopyValue label="Command" value={`curl -fsSL ${origin}/cli/install.sh | bash`} />
              <p className="tw:m-0">
                Already use the CLI for another instance? Install into a separate CLI profile, so
                both keep working, and run its commands as{' '}
                <Code>agnes --profile {cliProfileName} &lt;command&gt;</Code>:
              </p>
              <CopyValue
                label="Command"
                value={`curl -fsSL ${origin}/cli/install.sh | AGNES_PROFILE=${cliProfileName} bash`}
              />
            </>
          ) : (
            <p className="tw:m-0">
              There is no one-line installer for Windows. Install <Code>uv</Code> first (
              <Code>winget install --id=astral-sh.uv</Code>), then use step 2 — the script downloads
              and installs the tools for you.
            </p>
          )}
          <Callout title="agnes not found in a new shell?">
            Add <Code>~/.local/bin</Code> to your <Code>PATH</Code>.
          </Callout>
        </div>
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

function TokenStep({
  number,
  client,
  automode,
}: {
  number: number
  client: HomeApi
  automode: boolean
}) {
  const { os } = useOs()
  const label = automode
    ? 'Copy launch command (includes your login)'
    : 'Copy save-token command (includes your login)'

  return (
    <Step
      number={number}
      title={automode ? "Launch Claude — we'll hand it your login first" : 'Save your login token'}
    >
      <p className="tw:m-0">
        {automode ? (
          <>
            One click copies a single line: it saves your login token to a file on this computer,
            then starts Claude. Paste it into your <strong>terminal</strong> and press Enter. If you
            skipped the Claude sign-in, the first launch opens the one-time browser sign-in now.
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
        Valid 90 days · lands in your clipboard only · shown on screen only if your browser blocks
        the clipboard and you ask for it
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
            reachable from this terminal — reopen the terminal (or install it first, above), then
            paste this command again.
          </p>
        </>
      ) : null}
    </Step>
  )
}

function ScriptStep({
  number,
  tokenStep,
  brandShort,
  workspaceDir,
  automode,
  setupScript,
  onboarded,
}: {
  number: number
  tokenStep: number
  brandShort: string
  workspaceDir: string
  automode: boolean
  setupScript: string
  onboarded: boolean
}) {
  const [copied, setCopied] = useState(false)
  const [guideOpen, setGuideOpen] = useState(false)
  const [fallback, setFallback] = useState<string | null>(null)

  const run = async () => {
    if (await copyText(setupScript, { copied: null, failed: null })) {
      setCopied(true)
      setGuideOpen(true)
    } else {
      setFallback(setupScript)
    }
  }

  return (
    <Step number={number} title="Get the install script and paste it into Claude">
      <p className="tw:m-0">
        The script carries no token. Click the button below. {brandShort} copies the install script
        to your clipboard. Then paste it into the Claude prompt
        {automode ? ` from step ${tokenStep}` : ''} (<Keys keys={['⌘', 'V']} /> on macOS,{' '}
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
      {onboarded ? null : (
        <Callout title="You're done when">
          the script finishes. This page switches to the installed view on its own once{' '}
          <Code>agnes onboard</Code> reports success.
        </Callout>
      )}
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
            No login token in this script — step {tokenStep} already saved that to a file on your
            machine.
          </p>
        </div>
      </DialogShell>
      <RevealDialog text={fallback} pasteTarget="Claude Code" onClose={() => setFallback(null)} />
    </Step>
  )
}

export function RevealDialog({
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
