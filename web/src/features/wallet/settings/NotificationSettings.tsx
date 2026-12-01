import { Button, Checkbox, RadioGroup } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { FactList, Note } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import {
  noticeSettingsApi,
  noticeSettingsKeys,
  type EmailMode,
  type NoticeSettings,
} from '../api/noticeSettings'
import { overviewKeys } from '../api/overview'
import { errorText } from '../format'
import { useWalletApi } from '../shell/useWalletOverview'
import { StateView } from '../../../patterns/StateView'

const ELIGIBILITY_TEXT: Record<NoticeSettings['eligible_for'], { label: string; detail: string }> =
  {
    wallet_notices: {
      label: 'You receive wallet notices',
      detail:
        'You manage the Agent Wallet, so every wallet notice reaches you, plus the notices addressed to you.',
    },
    addressed_only: {
      label: 'You receive only notices addressed to you',
      detail:
        'Such as the use of your own Spending Allowance. Wallet-wide notices go to the people who manage the Agent Wallet.',
    },
  }

const MODES: { value: EmailMode; label: string; description: string }[] = [
  { value: 'all', label: 'Every notice', description: 'Every notice you receive is also emailed.' },
  {
    value: 'urgent',
    label: 'Urgent only',
    description:
      'Only urgent notices are emailed: reconciliation halted, unexplained outflow, RPC mismatch, low balance and an unresolved purchase.',
  },
  { value: 'none', label: 'No email', description: 'No notice is emailed.' },
]

function filterText(brand: string): string {
  return `This filters which of the notices you already receive are also emailed. It does not subscribe you to more notices, and every notice still appears in ${brand}.`
}

function EmailForm({ settings }: { settings: NoticeSettings }) {
  const api = useWalletApi()
  const brand = useRouteContext({ from: '__root__' }).bootstrap.instance.brand
  const client = useMemo(() => noticeSettingsApi(api), [api])
  const queryClient = useQueryClient()
  const [mode, setMode] = useState<EmailMode>(settings.email_mode)
  const [muted, setMuted] = useState<string[]>(settings.muted_kinds)
  const save = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: (next: { mode: EmailMode; muted: string[] }) => client.set(next.mode, next.muted),
    onSuccess: (data) => {
      queryClient.setQueryData(noticeSettingsKeys.all, data)
      void queryClient.invalidateQueries({ queryKey: overviewKeys.all })
      setMode(data.email_mode)
      setMuted(data.muted_kinds)
    },
  })
  const toggleKind = (kind: string, checked: boolean) => {
    save.reset()
    setMuted((current) => (checked ? [...current, kind] : current.filter((k) => k !== kind)))
  }
  const disabled = !settings.email_available
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <strong id="wallet-email-mode">Email</strong>
      {disabled && (
        <Note tone="neutral">
          <span>Email is not configured on this instance</span>
        </Note>
      )}
      <RadioGroup<EmailMode>
        aria-labelledby="wallet-email-mode"
        value={mode}
        disabled={disabled}
        onValueChange={(value) => {
          save.reset()
          setMode(value)
        }}
      >
        {MODES.map((m) => (
          <RadioGroup.Item key={m.value} value={m.value} description={m.description}>
            {m.label}
          </RadioGroup.Item>
        ))}
      </RadioGroup>
      <p className="tw:m-0" style={{ color: 'var(--ds-text-secondary)' }}>
        {filterText(brand)}
      </p>
      <strong id="wallet-muted-kinds">Hide from Recent activity and email</strong>
      <fieldset
        aria-labelledby="wallet-muted-kinds"
        className="tw:m-0 tw:flex tw:flex-col tw:gap-1 tw:border-0 tw:p-0"
      >
        {settings.mutable_kinds.map((item) => (
          <Checkbox
            key={item.kind}
            id={`wallet-muted-${item.kind}`}
            aria-label={item.label}
            checked={muted.includes(item.kind)}
            onCheckedChange={(checked) => toggleKind(item.kind, checked === true)}
          >
            {item.label}
          </Checkbox>
        ))}
      </fieldset>
      <p className="tw:m-0" style={{ color: 'var(--ds-text-secondary)' }}>
        Urgent notices and anything in Needs action always reach you. The Notices log keeps every
        notice.
      </p>
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Button
          type="button"
          variant="primary"
          disabled={save.isPending}
          onClick={() => save.mutate({ mode, muted })}
        >
          {save.isPending ? 'Saving…' : 'Save notification settings'}
        </Button>
        {save.isSuccess && <span role="status">Notification settings saved.</span>}
        {save.isError && (
          <span role="alert">{`Could not save the notification settings: ${errorText(save.error)}`}</span>
        )}
      </span>
    </div>
  )
}

export function NotificationSettings() {
  const api = useWalletApi()
  const client = useMemo(() => noticeSettingsApi(api), [api])
  const settings = useQuery({ queryKey: noticeSettingsKeys.all, queryFn: client.get })
  const data = settings.data
  return (
    <SectionCard id="notifications" title="Notifications">
      {data ? (
        <div className="tw:flex tw:flex-col tw:gap-3">
          <FactList
            facts={[
              {
                label: 'Which notices',
                value: (
                  <span className="tw:flex tw:flex-col">
                    <strong>{ELIGIBILITY_TEXT[data.eligible_for].label}</strong>
                    <span>{ELIGIBILITY_TEXT[data.eligible_for].detail}</span>
                  </span>
                ),
              },
            ]}
          />
          <EmailForm settings={data} />
        </div>
      ) : settings.isError ? (
        <p role="alert" className="tw:m-0">
          {`Failed to load notification settings: ${errorText(settings.error)}`}
        </p>
      ) : (
        <StateView state="loading" message="Loading notification settings…" />
      )}
    </SectionCard>
  )
}
