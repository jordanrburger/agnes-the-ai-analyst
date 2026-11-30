import { Button, FormGroup, Label, MessageBubble, TextInput } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AppLink } from '../../patterns/AppLink'
import type { LandingApi } from './landingApi'
import { nudgeIntro, rememberNudgeDismissed, verifyErrorCopy } from './notifyOffer'
import { enableBrowserNotify } from './shellBridge'
import type { NotifyNudge } from './useNotifyNudge'

export const NotifyOfferCard = ({
  nudge,
  seed,
  client,
}: {
  nudge: NotifyNudge
  seed: string
  client: LandingApi
}) => {
  const [settled, setSettled] = useState<string | null>(null)
  const [steps, setSteps] = useState(false)
  const [code, setCode] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [asking, setAsking] = useState(false)
  const verify = useMutation({
    mutationFn: (value: string) => client.verifyTelegram(value),
    onSuccess: () => setSettled("Telegram connected ✓ — I'll message you when this finishes."),
    onError: (failure: unknown) => setError(verifyErrorCopy(failure)),
    meta: { success: { inPlace: true }, errorShownInline: true },
  })
  const submit = () => {
    setError(null)
    const value = code.trim()
    if (!value) {
      setError('Enter the 6-digit code Telegram sent you.')
      return
    }
    verify.mutate(value)
  }
  return (
    <MessageBubble
      variant="assistant"
      avatar={<AgentAvatar seed={seed} size={24} kind="default" />}
    >
      <section aria-label="Get notified" className="tw:flex tw:flex-col tw:gap-3">
        <p className="tw:m-0">{nudgeIntro(nudge.stillRunning)}</p>
        <p className="tw:m-0 tw:text-sm tw:font-semibold">Get notified</p>
        {settled ? (
          <p className="tw:m-0 tw:text-sm">{settled}</p>
        ) : (
          <>
            <div className="tw:flex tw:flex-wrap tw:gap-2">
              {nudge.browser && (
                <Button
                  size="small"
                  disabled={asking}
                  onClick={() => {
                    setAsking(true)
                    void enableBrowserNotify().then((granted) => {
                      setAsking(false)
                      if (granted) setSettled("Done — I'll notify you here.")
                    })
                  }}
                >
                  Notify me in this browser
                </Button>
              )}
              {nudge.telegram && (
                <Button
                  size="small"
                  variant={nudge.browser ? 'secondary' : 'primary'}
                  onClick={() => setSteps(true)}
                >
                  Ping me on Telegram
                </Button>
              )}
              <Button
                size="small"
                variant="secondary"
                onClick={() => {
                  rememberNudgeDismissed()
                  setSettled('No problem — you can switch this on later in your profile.')
                }}
              >
                Not now
              </Button>
            </div>
            {steps && nudge.telegram && (
              <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
                <ol className="tw:m-0 tw:pl-5">
                  <li>
                    Message <code>/start</code> to <strong>@{nudge.telegram}</strong> on Telegram
                  </li>
                  <li>Enter the 6-digit code it replies with</li>
                </ol>
                <FormGroup>
                  <Label htmlFor="chat-notify-code">Telegram verification code</Label>
                  <div className="tw:flex tw:gap-2">
                    <TextInput
                      id="chat-notify-code"
                      value={code}
                      onValueChange={setCode}
                      placeholder="6-digit code"
                      maxLength={6}
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      autoFocus
                      onKeyDown={(event) => {
                        if (event.key !== 'Enter') return
                        event.preventDefault()
                        if (!verify.isPending) submit()
                      }}
                    />
                    <Button size="small" disabled={verify.isPending} onClick={submit}>
                      {verify.isPending ? 'Verifying…' : 'Verify'}
                    </Button>
                  </div>
                </FormGroup>
                {error && (
                  <p role="alert" className="tw:m-0 tw:text-destructive">
                    {error}
                  </p>
                )}
              </div>
            )}
          </>
        )}
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          Change this any time in{' '}
          <AppLink href="/settings/notifications" className="tw:text-primary">
            Settings
          </AppLink>
          .
        </p>
      </section>
    </MessageBubble>
  )
}
