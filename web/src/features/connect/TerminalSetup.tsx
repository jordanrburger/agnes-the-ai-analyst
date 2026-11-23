import { Button, ButtonInline, Collapsible } from '@keboola/design'
import { useState } from 'react'
import { errorDetail } from '../../api/errors'
import {
  CodeBlock,
  ConfirmAction,
  CopyValue,
  Note,
  SetupCopyChip,
  SetupSteps,
  StateView,
} from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { copyText } from '../../patterns/useCopy'
import type { HomeApi } from '../home/api'
import { RevealDialog, tokenCommand, tokenName } from '../home/CliSetup'
import { Code, OsTabs, useOs } from '../home/parts'

export interface TerminalSetupProps {
  client: HomeApi
  brandShort: string
  workspaceDir: string
  automode: boolean
  setupScript: string
  onboarded: boolean
  onMarkOnboarded: () => Promise<void>
}

function LoginStep({ client, automode }: { client: HomeApi; automode: boolean }) {
  const { os } = useOs()
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <OsTabs />
      <CopyValue
        key={os}
        label={automode ? 'Copy the launch command' : 'Copy the login command'}
        pendingLabel="Preparing your login…"
        copiedLabel="Copied. Paste it into your terminal"
        obtain={async () => tokenCommand(os, await client.mintLoginToken(tokenName()), automode)}
        obtainFailedText="Couldn't prepare your login. Try again."
        copyFailedText="Your browser blocked the clipboard. Copy again, or show the command once and copy it yourself."
        revealLabel="Show the command once"
        revealTitle="Copy the command"
        revealHint="Paste it into your terminal, not into a Claude chat: the chat would keep your login."
      />
    </div>
  )
}

function ScriptAction({ setupScript }: { setupScript: string }) {
  const [copied, setCopied] = useState(false)
  const [fallback, setFallback] = useState<string | null>(null)
  const copy = async () => {
    if (await copyText(setupScript, { copied: 'Copied. Paste it into Claude', failed: null })) {
      setCopied(true)
    } else {
      setFallback(setupScript)
    }
  }
  return (
    <>
      <Button type="button" onClick={copy}>
        {copied ? 'Copied. Paste it into Claude' : 'Copy the setup script'}
      </Button>
      <RevealDialog text={fallback} pasteTarget="Claude" onClose={() => setFallback(null)} />
    </>
  )
}

function ScriptPreview({ setupScript }: { setupScript: string }) {
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline>Read the script first</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <div className="tw:mt-2">
          <CodeBlock label="Setup script" code={setupScript} />
        </div>
      </Collapsible.Content>
    </Collapsible>
  )
}

function Onboarding({ onMarkOnboarded }: { onMarkOnboarded: () => Promise<void> }) {
  const [confirm, setConfirm] = useState(false)
  const [marking, setMarking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const mark = async () => {
    if (marking) return
    setMarking(true)
    setError(null)
    try {
      await onMarkOnboarded()
    } catch (err) {
      setError(`Couldn't mark you as set up: ${errorDetail(err)}.`)
      setMarking(false)
      setConfirm(false)
    }
  }
  return (
    <>
      <div role="status" aria-live="polite">
        <Note
          tone="neutral"
          action={{
            label: marking ? 'Marking…' : 'Already set up? Mark me as done',
            onClick: () => setConfirm(true),
          }}
        >
          This page notices on its own when the setup script finishes.
        </Note>
      </div>
      {error ? (
        <StateView
          state="failed"
          message={error}
          action={
            <Button onClick={() => void mark()}>
              Try again
            </Button>
          }
        />
      ) : null}
      <ConfirmAction
        open={confirm}
        title="Mark yourself as set up?"
        body="This hides the setup steps on your account. You can undo it later with “Mark me as offboarded”."
        confirmLabel="Mark me as set up"
        busyLabel="Marking…"
        busy={marking}
        tone="primary"
        onCancel={() => setConfirm(false)}
        onConfirm={mark}
      />
    </>
  )
}

export function TerminalSetup({
  client,
  brandShort,
  workspaceDir,
  automode,
  setupScript,
  onboarded,
  onMarkOnboarded,
}: TerminalSetupProps) {
  const steps = [
    {
      id: 'login',
      title: automode ? 'Start Claude with your login' : 'Save your login',
      body: (
        <p>
          {automode
            ? 'This copies one line that saves your login on this computer and starts Claude Code. Paste it into a terminal and press Enter.'
            : 'This copies one line that saves your login on this computer. Paste it into a terminal, press Enter, then start Claude Code with '}
          {automode ? null : (
            <>
              <Code>claude</Code>.
            </>
          )}
        </p>
      ),
      actions: <LoginStep client={client} automode={automode} />,
      extra: (
        <p>Your login stays in a file on this computer for 90 days. It never goes into the chat.</p>
      ),
    },
    {
      id: 'script',
      title: 'Paste the setup script into Claude',
      body: (
        <p>
          Paste it at Claude's prompt and press Enter. It sets up <Code>~/{workspaceDir}</Code> in
          about 5 minutes.
        </p>
      ),
      actions: <ScriptAction setupScript={setupScript} />,
      extra: <ScriptPreview setupScript={setupScript} />,
    },
    {
      id: 'check',
      title: 'Check it works',
      body: (
        <>
          <p>
            When Claude is done, type <Code>/exit</Code> and run:
          </p>
          <SetupCopyChip label="the command" mono value="agnes catalog" />
        </>
      ),
      extra: (
        <p>
          A list of your tables means you're set. Start Claude again with <Code>claude</Code> any
          time you want to ask {brandShort} something.
        </p>
      ),
    },
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <SetupSteps steps={steps} label={`Set up ${brandShort} in the terminal`} />
      {onboarded ? null : <Onboarding onMarkOnboarded={onMarkOnboarded} />}
    </div>
  )
}

export function TerminalAllowNote({ brandShort }: { brandShort: string }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0">
        It starts Claude Code in auto mode and pre-approves the {brandShort} CLI's own commands, so
        the setup doesn't stop for a yes or no on each one. Claude still asks before anything it
        judges risky, and a plain <Code>claude</Code> later starts without it.
      </p>
      <p className="tw:m-0">
        The setup also adds a reviewed allowlist to <Code>~/.claude/settings.local.json</Code>.{' '}
        <AppLink href="/setup-advanced#yolo">What it allows</AppLink>
      </p>
    </div>
  )
}
