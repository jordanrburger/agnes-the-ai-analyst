import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { ConfirmAction, FactList, Note, StateView, type Fact } from '../../patterns'
import type { FormSections } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { profileKeys, type MeProfileApi, type Profile } from './api'

const BROWSER_KEY = 'agnes.notify.browser'

function readBrowserPref(): boolean {
  try {
    return window.localStorage.getItem(BROWSER_KEY) === '1'
  } catch {
    return false
  }
}

function writeBrowserPref(on: boolean) {
  try {
    if (on) window.localStorage.setItem(BROWSER_KEY, '1')
    else window.localStorage.removeItem(BROWSER_KEY)
  } catch {
    return
  }
}

const hasNotificationApi = () => typeof window !== 'undefined' && 'Notification' in window

function BrowserControl() {
  const [on, setOn] = useState(readBrowserPref)
  const [permission, setPermission] = useState(() =>
    hasNotificationApi() ? Notification.permission : 'default',
  )
  useEffect(() => {
    if (!hasNotificationApi()) return
    const sync = () => setPermission(Notification.permission)
    window.addEventListener('focus', sync)
    document.addEventListener('visibilitychange', sync)
    return () => {
      window.removeEventListener('focus', sync)
      document.removeEventListener('visibilitychange', sync)
    }
  }, [])
  const blocked = permission === 'denied'
  const enabled = on && permission === 'granted'
  const toggle = async () => {
    if (enabled) {
      writeBrowserPref(false)
      setOn(false)
      return
    }
    const result =
      Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission()
    setPermission(result)
    const next = result === 'granted'
    writeBrowserPref(next)
    setOn(next)
  }
  return (
    <span className="tw:flex tw:items-center tw:gap-3">
      <span>
        {blocked
          ? 'Blocked. Allow notifications for this site in your browser settings.'
          : enabled
            ? 'On'
            : 'Off'}
      </span>
      {blocked ? null : (
        <Button variant="secondary" size="small" onClick={() => void toggle()}>
          {enabled ? 'Disable' : 'Enable'}
        </Button>
      )}
    </span>
  )
}

function TelegramControl({ profile, api }: { profile: Profile; api: MeProfileApi }) {
  const queryClient = useQueryClient()
  const [linking, setLinking] = useState(false)
  const [code, setCode] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [confirmUnlink, setConfirmUnlink] = useState(false)
  const refresh = () => queryClient.invalidateQueries({ queryKey: profileKeys.profile })
  const verify = useMutation({
    mutationFn: (value: string) => api.verifyTelegram(value),
    onSuccess: async () => {
      setLinking(false)
      setCode('')
      setError(null)
      toast.success('Telegram connected')
      await refresh()
    },
    onError: (e) => setError(e instanceof Error && e.message ? e.message : 'Verification failed.'),
  })
  const unlink = useMutation({
    mutationFn: () => api.unlinkTelegram(),
    onSuccess: async () => {
      setConfirmUnlink(false)
      toast.success('Telegram unlinked')
      await refresh()
    },
    onError: () => toast.error('Unlinking Telegram failed.'),
  })
  const submit = () => {
    const value = code.trim()
    if (!/^[0-9]{6}$/.test(value)) {
      setError('Please enter a 6-digit code.')
      return
    }
    setError(null)
    verify.mutate(value)
  }
  if (profile.telegram.linked)
    return (
      <span className="tw:flex tw:items-center tw:gap-3">
        <span>Connected</span>
        <Button variant="secondary" size="small" onClick={() => setConfirmUnlink(true)}>
          Unlink
        </Button>
        <ConfirmAction
          open={confirmUnlink}
          title="Unlink Telegram?"
          body="You will stop receiving notifications."
          confirmLabel="Unlink"
          busyLabel="Unlinking…"
          busy={unlink.isPending}
          tone="danger"
          onCancel={() => setConfirmUnlink(false)}
          onConfirm={() => unlink.mutate()}
        />
      </span>
    )
  if (!linking)
    return (
      <span className="tw:flex tw:items-center tw:gap-3">
        <span>Not linked</span>
        <Button variant="secondary" size="small" onClick={() => setLinking(true)}>
          Link
        </Button>
      </span>
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <ol>
        <li>
          Message <code>/start</code> to <strong>@{profile.telegram.bot_username}</strong> on
          Telegram
        </li>
        <li>Enter the 6-digit verification code it replies with</li>
      </ol>
      <FormGroup>
        <Label htmlFor="telegram-code">Verification code</Label>
        <TextInput
          id="telegram-code"
          inputMode="numeric"
          maxLength={6}
          autoComplete="one-time-code"
          value={code}
          onValueChange={(value) => setCode(String(value))}
        />
      </FormGroup>
      {error ? <Note tone="warn">{error}</Note> : null}
      <span className="tw:flex tw:gap-2">
        <Button variant="primary" onClick={submit} disabled={verify.isPending}>
          {verify.isPending ? 'Verifying…' : 'Verify'}
        </Button>
        <Button variant="invisible" onClick={() => setLinking(false)}>
          Cancel
        </Button>
      </span>
    </div>
  )
}

function googleChatLabel(on: boolean, profile: Profile): string {
  if (!on) return 'Off'
  if (profile.google_chat === 'not_configured') return 'On, not set up yet'
  if (profile.google_chat === 'not_reachable') return "On, can't reach you"
  return 'On'
}

function googleChatNote(on: boolean, profile: Profile, brand: string): string | null {
  if (!on) return null
  if (profile.google_chat === 'not_configured')
    return profile.is_admin
      ? "Google Chat isn't set up on this instance yet. Store the service account key on the Google Chat card in the integrations settings."
      : `Google Chat isn't set up on this instance yet. Ask your admin if you'd like ${brand} to reach you there.`
  if (profile.google_chat === 'not_reachable')
    return profile.is_admin
      ? `${brand} can't reach you in Google Chat. Send a test message from the Google Chat card in the integrations settings to see why.`
      : `${brand} can't reach you in Google Chat. Ask your admin to check the Google Chat setup.`
  return null
}

function GoogleChatControl({
  profile,
  api,
  saved,
}: {
  profile: Profile
  api: MeProfileApi
  saved: UseQueryResult<boolean>
}) {
  const queryClient = useQueryClient()
  const change = useMutation({
    mutationFn: (next: boolean) => api.setGoogleChatNotifications(next),
    onSuccess: (data) => {
      queryClient.setQueryData(profileKeys.googleChat, data.google_chat_notifications)
      toast.success(
        data.google_chat_notifications
          ? 'Google Chat messages turned on'
          : 'Google Chat messages turned off',
      )
    },
    onError: () => {
      toast.error('Changing Google Chat messages failed.')
      return queryClient.invalidateQueries({ queryKey: profileKeys.googleChat })
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: profileKeys.profile }),
  })
  if (saved.isPending)
    return <StateView state="loading" message="Loading your Google Chat setting…" />
  if (saved.isError)
    return (
      <StateView
        state="failed"
        message="Your Google Chat setting could not be loaded."
        action={
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={saved.isFetching}
            onClick={() => void saved.refetch()}
          >
            Try again
          </Button>
        }
      />
    )
  const on = saved.data
  return (
    <span className="tw:flex tw:items-center tw:gap-3">
      <span>{googleChatLabel(on, profile)}</span>
      <Button
        variant="secondary"
        size="small"
        disabled={change.isPending || saved.isFetching}
        onClick={() => change.mutate(!on)}
      >
        {on ? 'Disable' : 'Enable'}
      </Button>
    </span>
  )
}

export const notificationsMeta = (profile: Profile) =>
  profile.telegram.linked ? 'Telegram connected' : undefined

export function NotificationsBody({
  profile,
  api,
  brand,
}: {
  profile: Profile
  api: MeProfileApi
  brand: string
}) {
  const googleChat = useQuery({
    queryKey: profileKeys.googleChat,
    queryFn: api.googleChatNotifications,
    enabled: !!profile.google_chat,
  })
  const googleChatHint =
    profile.google_chat && googleChat.isSuccess
      ? googleChatNote(googleChat.data, profile, brand)
      : null
  const facts: Fact[] = []
  if (profile.telegram.bot_username || profile.telegram.linked)
    facts.push({
      key: 'telegram',
      label: 'Telegram',
      value: <TelegramControl profile={profile} api={api} />,
    })
  if (profile.google_chat)
    facts.push({
      key: 'google-chat',
      label: 'Google Chat',
      value: <GoogleChatControl profile={profile} api={api} saved={googleChat} />,
    })
  if (hasNotificationApi())
    facts.push({ key: 'browser', label: 'This browser', value: <BrowserControl /> })
  return (
    <div>
      {profile.telegram.bot_username || profile.telegram.linked ? null : (
        <Note tone="neutral">
          {profile.is_admin
            ? `Telegram isn't set up on this instance. To turn it on, set TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME on the server.`
            : `Telegram isn't set up on this instance. Ask your admin if you'd like ${brand} to reach you there.`}
        </Note>
      )}
      {googleChatHint ? <Note tone="neutral">{googleChatHint}</Note> : null}
      <FactList facts={facts} layout="columns" />
    </div>
  )
}

export function CommentEmailsBody({
  profile,
  api,
  form,
}: {
  profile: Profile
  api: MeProfileApi
  form: FormSections
}) {
  const queryClient = useQueryClient()
  const current = profile.artifact_comment_emails ?? 'all'
  return form.body(
    {
      id: 'artifact-comment-emails',
      title: 'Artifact comment emails',
      fields: [
        {
          kind: 'select',
          name: 'choice',
          label: 'Email me about',
          options: [
            { value: 'all', label: 'Mentions and replies in threads I am part of' },
            { value: 'mentions', label: 'Mentions only' },
            { value: 'none', label: 'Nothing' },
          ],
          help: 'This changes email only; mentions still reach you in the app.',
        },
      ],
      values: { choice: current },
      submitLabel: 'Save',
      onSubmit: async (values) => {
        const value = values.choice
        await api.setArtifactCommentEmails(value === 'mentions' || value === 'none' ? value : 'all')
        await queryClient.invalidateQueries({ queryKey: profileKeys.profile })
        toast.success('Comment emails saved')
      },
    },
    current,
  )
}
