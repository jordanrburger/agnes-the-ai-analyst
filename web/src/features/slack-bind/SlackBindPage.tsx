import { Button } from '@keboola/design'
import { useState } from 'react'
import type { BindOutcome } from './api'

type BindState = 'confirm' | 'pending' | 'missing' | BindOutcome

export interface SlackBindPageProps {
  brand: string
  email: string
  code: string | null
  bind: (code: string) => Promise<BindOutcome>
}

function CheckCircle() {
  return (
    <svg
      className="ui-ico"
      width={22}
      height={22}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" />
      <path d="m8.5 12 2.5 2.5 4.5-4.5" />
    </svg>
  )
}

export function SlackBindPage({ brand, email, code, bind }: SlackBindPageProps) {
  const [state, setState] = useState<BindState>(code ? 'confirm' : 'missing')

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!code) return
    setState('pending')
    setState(await bind(code))
  }

  return <div className="confirm-screen">{body()}</div>

  function body() {
    switch (state) {
      case 'confirm':
      case 'pending':
        return (
          <>
            <h1>Link your Slack identity?</h1>
            <p>
              This links the Slack account that requested this code to your {brand} account{' '}
              <strong>{email}</strong>. Only continue if you started this from a Slack DM to{' '}
              <strong>{brand}</strong>.
            </p>
            <form onSubmit={submit}>
              <Button type="submit" variant="primary" disabled={state === 'pending'}>
                Link my Slack
              </Button>
            </form>
          </>
        )
      case 'ok':
        return (
          <>
            <h1>
              <CheckCircle /> Slack connected
            </h1>
            <p>
              Your Slack identity is now linked to <strong>{email}</strong>.
            </p>
            <p>
              Head back to Slack and message <strong>{brand}</strong> — it will recognize you and
              answer with your data. You only need to do this once.
            </p>
          </>
        )
      case 'invalid':
        return (
          <>
            <h1>Link expired or invalid</h1>
            <p>
              That binding link is no longer valid — codes expire after 10 minutes and can only be
              used once. Message <strong>{brand}</strong> in Slack again to get a fresh link.
            </p>
          </>
        )
      case 'throttled':
        return (
          <>
            <h1>Too many attempts</h1>
            <p>
              Too many binding attempts in a short window. Please wait a few minutes, then open the
              link from Slack again.
            </p>
          </>
        )
      case 'missing':
        return (
          <>
            <h1>Nothing to bind</h1>
            <p>
              This page links your Slack identity to {brand}. Open it from the link{' '}
              <strong>{brand}</strong> sends you in a Slack DM.
            </p>
          </>
        )
      default:
        return (
          <>
            <h1>Something went wrong</h1>
            <p>
              The binding couldn&rsquo;t be completed. Message <strong>{brand}</strong> in Slack
              again for a fresh link.
            </p>
          </>
        )
    }
  }
}
