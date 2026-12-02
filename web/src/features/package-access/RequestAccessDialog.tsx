import { Button, Checkbox, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { AppLink } from '../../patterns/AppLink'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import {
  REASON_MAX,
  type PackageAccessClient,
  type PackageAccessCreated,
  type RestrictedTable,
} from './api'
import { RequestStateLine } from './RequestStateLine'

export interface RequestAccessDialogProps {
  slug: string
  packageName: string
  destination: 'url' | 'webhook'
  tables: RestrictedTable[]
  preselected: string[]
  client: PackageAccessClient
  onRequested: (created: PackageAccessCreated) => void
  onClose: () => void
}

const NOTE: Record<RestrictedTable['state'], string> = {
  no_access: 'No access',
  partial: 'Some columns hidden',
  passthrough: 'Your own access in the source decides',
}

export function RequestAccessDialog({
  slug,
  packageName,
  destination,
  tables,
  preselected,
  client,
  onRequested,
  onClose,
}: RequestAccessDialogProps) {
  const reasonId = useId()
  const [picked, setPicked] = useState<string[]>(preselected)
  const [reason, setReason] = useState('')
  const [opened, setOpened] = useState<PackageAccessCreated | null>(null)
  const [sent, setSent] = useState<PackageAccessCreated | null>(null)
  const packageLevel = tables.length === 0

  const send = useMutation({
    mutationFn: () => client.create(slug, packageLevel ? [] : picked, reason),
    meta: {
      success: destination === 'url' ? { inPlace: true } : 'Request sent',
      errorShownInline: true,
    },
    onSuccess: (created) => {
      onRequested(created)
      if (!created.url) {
        if (created.requests.some((r) => r.receiver_request_id || r.status_url))
          return setSent(created)
        return onClose()
      }
      const tab = window.open(created.url, '_blank')
      if (tab) {
        tab.opener = null
        toast.success('Request form opened')
        return onClose()
      }
      setOpened(created)
    },
  })

  const toggle = (id: string, on: boolean) =>
    setPicked((current) => (on ? [...current, id] : current.filter((t) => t !== id)))
  const blocked = !packageLevel && picked.length === 0

  if (sent) {
    return (
      <DialogShell
        open
        title="Request sent"
        onDismiss={onClose}
        actions={
          <Button type="button" variant="invisible" onClick={onClose}>
            Done
          </Button>
        }
      >
        {sent.requests.map((r) => (
          <div key={r.id} className="tw:flex tw:flex-col tw:gap-1">
            <span className="tw:font-medium">
              {r.tables.map((id) => tables.find((t) => t.id === id)?.name ?? id).join(', ') ||
                'The data package'}
            </span>
            <RequestStateLine request={r} />
          </div>
        ))}
      </DialogShell>
    )
  }

  if (opened?.url) {
    return (
      <DialogShell
        open
        title="Request opened"
        body="Your browser blocked the new tab. Open the request form to finish."
        onDismiss={onClose}
        actions={
          <Button type="button" variant="invisible" onClick={onClose}>
            Done
          </Button>
        }
      >
        <AppLink href={opened.url} external>
          Open the request form
        </AppLink>
      </DialogShell>
    )
  }

  return (
    <DialogShell
      open
      title="Request access"
      body={
        packageLevel
          ? 'Ask for access to this data package.'
          : `Pick the tables of the ${packageName} data package you need access to.`
      }
      onDismiss={onClose}
      initialFocusId={reasonId}
      dirty={reason.length > 0}
      error={send.error ? humanError(send.error) : undefined}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={send.isPending}
            disabledReason={
              blocked
                ? 'Pick at least one table.'
                : reason.length > REASON_MAX
                  ? `Shorten the reason to ${REASON_MAX} characters.`
                  : undefined
            }
            onClick={() => send.mutate()}
          >
            {send.isPending ? 'Sending…' : 'Request access'}
          </Button>
        </>
      }
    >
      {!packageLevel && (
        <FormGroup>
          <Label>Tables</Label>
          {tables.map((table) => (
            <Checkbox
              key={table.id}
              checked={picked.includes(table.id)}
              onCheckedChange={(on) => toggle(table.id, on === true)}
            >
              {table.name} · {NOTE[table.state]}
            </Checkbox>
          ))}
          {blocked && <FormGroup.Help>Pick at least one table.</FormGroup.Help>}
        </FormGroup>
      )}
      <FormGroup>
        <Label htmlFor={reasonId}>Reason (optional)</Label>
        <Textarea
          id={reasonId}
          value={reason}
          minRows={3}
          maxRows={8}
          onValueChange={setReason}
          placeholder="What you need it for"
        />
        <FormGroup.Help>
          {reason.length} / {REASON_MAX}
        </FormGroup.Help>
        {reason.length > REASON_MAX && (
          <FormGroup.Error>
            The reason is too long. Keep it under {REASON_MAX} characters.
          </FormGroup.Error>
        )}
      </FormGroup>
    </DialogShell>
  )
}
