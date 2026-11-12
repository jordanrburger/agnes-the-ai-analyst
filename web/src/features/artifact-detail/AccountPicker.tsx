import { FormGroup, Label, Select } from '@keboola/design'
import { useId } from 'react'
import { AppLink, Note } from '../../patterns'
import type { DataPanel } from './api'
import { audienceHint } from './data'
import { pluralWord } from '../../patterns/pluralize'

export interface AccountPickerProps {
  panel: DataPanel
  value: string
  pageAdmin: boolean
  onChange: (account: string) => void
}

const otherAccountsText = (count: number) =>
  `${count} other service ${pluralWord(count, 'account is', 'accounts are')} not enabled — enable one in Admin → Users → Service accounts`

export function AccountPicker({ panel, value, pageAdmin, onChange }: AccountPickerProps) {
  const id = useId()
  const accounts = panel.backing_accounts ?? []
  const chosen = accounts.find((a) => a.id === value)
  const adminNote = pageAdmin && (
    <AppLink href="/admin/users#sa-table">
      {(panel.other_service_accounts ?? 0) > 0
        ? otherAccountsText(panel.other_service_accounts ?? 0)
        : 'Manage service accounts'}
    </AppLink>
  )
  if (accounts.length === 0)
    return (
      <div className="tw:flex tw:flex-col tw:gap-1">
        <p className="tw:m-0">
          No technical account is available for artifacts yet. Ask an admin to allow a technical
          account for artifacts — they choose which groups it may serve.
        </p>
        {adminNote}
      </div>
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <FormGroup>
        <Label htmlFor={id}>Technical account</Label>
        <Select
          id={id}
          placeholder="Choose an account…"
          items={accounts.map((a) => ({
            value: a.id,
            label: a.unreadable_tables?.length
              ? `${a.label} (cannot read ${a.unreadable_tables.join(', ')})`
              : a.label,
          }))}
          value={value}
          onValueChange={(next) => next && onChange(next)}
        />
      </FormGroup>
      <span className="tw:text-muted-foreground">{audienceHint(chosen?.audience_names)}</span>
      {chosen && pageAdmin && (
        <AppLink href={`/admin/users/${encodeURIComponent(chosen.id)}`}>Open account</AppLink>
      )}
      {chosen?.unreadable_tables?.length ? (
        <Note tone="warn">
          This account cannot read {chosen.unreadable_tables.join(', ')}, which your queries use. An
          admin has to give it access before it can fetch these numbers, or pick another account.
        </Note>
      ) : null}
      <p className="tw:m-0 tw:text-muted-foreground">
        The numbers are fetched with this account's access, not yours or the reader's. An admin
        manages its access and who it may serve. Only accounts an admin enabled for artifacts
        (Artifact audience) are offered.
      </p>
      {adminNote}
    </div>
  )
}
