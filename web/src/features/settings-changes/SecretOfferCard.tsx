import { Button } from '@keboola/design'
import { useState } from 'react'
import { CopyValue } from '../../patterns'
import { toast } from '../../patterns/toast'
import {
  changeErrorText,
  type OfferedSecret,
  type SecretCard,
  type SettingsChangesClient,
} from './api'
import { AppSecretOfferCard } from './AppSecretOfferCard'
import { SecretForm } from './SecretForm'
import { useBrand } from '../../brand'

export function SecretOfferCard({
  card,
  client,
}: {
  card: OfferedSecret
  client: SettingsChangesClient
}) {
  return card.kind === 'data_app_secret' ? (
    <AppSecretOfferCard card={card} client={client} />
  ) : (
    <AgentSecretOfferCard card={card} client={client} />
  )
}

function AgentSecretOfferCard({
  card,
  client,
}: {
  card: SecretCard
  client: SettingsChangesClient
}) {
  const brand = useBrand()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [issued, setIssued] = useState('')
  const frame = 'tw:flex tw:flex-col tw:gap-3 tw:border tw:border-border tw:bg-card tw:p-3'
  const run = (work: () => Promise<string | null>, done: string) => {
    setBusy(true)
    work().then(
      (secret) => {
        setBusy(false)
        setIssued(secret ?? '')
        setOpen(Boolean(secret))
        toast.success(done)
      },
      (error: unknown) => {
        setBusy(false)
        toast.error(changeErrorText(error))
      },
    )
  }
  return (
    <section
      aria-label={card.label}
      className={frame}
      style={{ borderRadius: 'var(--ds-radius-card)' }}
    >
      <span className="tw:text-sm tw:font-semibold">
        {card.agent_name ? `${card.agent_name}: ${card.label}` : card.label}
      </span>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        This form sends the secret straight to {brand.full} from your browser. It never goes into
        this chat or to the agent.
      </p>
      {issued ? (
        <>
          <p className="tw:m-0 tw:text-sm">
            Copy it now. It is shown once and cannot be read again.
          </p>
          <CopyValue label={card.label} value={issued} secret />
        </>
      ) : open ? (
        <SecretForm card={card} client={client} busy={busy} run={run} />
      ) : (
        <div>
          <Button type="button" size="small" onClick={() => setOpen(true)}>
            Open secure form
          </Button>
        </div>
      )}
    </section>
  )
}
