import { Button, FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import type { FeedbackItem, PageContext } from './types'

const ANY = '__any__'

export function muteScope(source: string, domain: string): string {
  if (source && domain) return `source:${source}:domain:${domain}`
  if (source) return `source:${source}`
  if (domain) return `domain:${domain}`
  return ''
}

export function TagDialog({
  context,
  initialSource,
  initialType,
  busy,
  onSubmit,
  onCancel,
}: {
  context: PageContext
  initialSource: string
  initialType: string
  busy: boolean
  onSubmit: (sourceId: string, resourceType: string, resourceId: string) => void
  onCancel: () => void
}) {
  const [source, setSource] = useState(initialSource || context.sources[0]?.id || '')
  const [type, setType] = useState(initialType || context.tag_types[0]?.key || '')
  const [resource, setResource] = useState('')
  const tagType = context.tag_types.find((option) => option.key === type)
  const resources = tagType?.resources ?? []
  const ready = source !== '' && type !== '' && resource.trim() !== ''
  return (
    <DialogShell
      open
      title="Tag a resource to a source"
      initialFocusId="sl-tag-resource"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onSubmit(source, type, resource.trim())}
            disabled={busy}
            disabledReason={ready ? undefined : 'Pick a source and type, and enter a resource.'}
          >
            Tag
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="sl-tag-source">Data source</Label>
        <Select
          id="sl-tag-source"
          items={context.sources.map((option) => ({ value: option.id, label: option.name }))}
          value={source}
          onValueChange={(value) => setSource(String(value ?? ''))}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sl-tag-type">What it is</Label>
        <Select
          id="sl-tag-type"
          items={context.tag_types.map((option) => ({ value: option.key, label: option.label }))}
          value={type}
          onValueChange={(value) => {
            setType(String(value ?? ''))
            setResource('')
          }}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sl-tag-resource">Which one</Label>
        {resources.length > 0 ? (
          <Select
            id="sl-tag-resource"
            items={resources.map((option) => ({ value: option.resource_id, label: option.label }))}
            value={resource}
            onValueChange={(value) => setResource(String(value ?? ''))}
          />
        ) : (
          <TextInput
            id="sl-tag-resource"
            value={resource}
            placeholder={tagType?.id_format ?? ''}
            onValueChange={setResource}
          />
        )}
      </FormGroup>
    </DialogShell>
  )
}

export function MuteDialog({
  context,
  busy,
  onSubmit,
  onCancel,
}: {
  context: PageContext
  busy: boolean
  onSubmit: (scope: string, reason: string, expiresAt: string | null) => void
  onCancel: () => void
}) {
  const [source, setSource] = useState('')
  const [domain, setDomain] = useState('')
  const [reason, setReason] = useState('')
  const [until, setUntil] = useState('')
  const scope = muteScope(source, domain)
  return (
    <DialogShell
      open
      title="Mute a check"
      initialFocusId="sl-mute-reason"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() =>
              onSubmit(
                scope,
                reason.trim(),
                until ? new Date(`${until}T23:59:59`).toISOString() : null,
              )
            }
            disabled={busy}
            disabledReason={scope ? undefined : 'Pick what to mute.'}
          >
            {scope ? `Mute ${scope}` : 'Mute'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="sl-mute-source">Data source</Label>
        <Select
          id="sl-mute-source"
          items={[
            { value: ANY, label: 'Any source' },
            ...context.mute_sources.map((option) => ({ value: option.id, label: option.label })),
          ]}
          value={source || ANY}
          onValueChange={(value) => setSource(value === ANY ? '' : String(value ?? ''))}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sl-mute-domain">Domain</Label>
        <Select
          id="sl-mute-domain"
          items={[
            { value: ANY, label: 'Any domain' },
            ...context.domains.map((option) => ({ value: option.key, label: option.label })),
          ]}
          value={domain || ANY}
          onValueChange={(value) => setDomain(value === ANY ? '' : String(value ?? ''))}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sl-mute-reason">Reason</Label>
        <Textarea
          id="sl-mute-reason"
          value={reason}
          placeholder="e.g. tracked in the Q3 modelling epic — no metric until it lands"
          onValueChange={setReason}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sl-mute-until">Un-silence itself on (optional)</Label>
        <TextInput id="sl-mute-until" type="date" value={until} onValueChange={setUntil} />
      </FormGroup>
    </DialogShell>
  )
}

export function ResolveDialog({
  item,
  busy,
  onSubmit,
  onCancel,
}: {
  item: FeedbackItem
  busy: boolean
  onSubmit: (note: string) => void
  onCancel: () => void
}) {
  const [note, setNote] = useState('')
  return (
    <DialogShell
      open
      title="Resolve this report"
      initialFocusId="sl-resolve-note"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onSubmit(note.trim())}
            disabled={busy}
            disabledReason={note.trim() ? undefined : 'Enter a resolution note.'}
          >
            Resolve
          </Button>
        </>
      }
    >
      <p>{item.question}</p>
      <FormGroup>
        <Label htmlFor="sl-resolve-note">What was done about it?</Label>
        <Textarea
          id="sl-resolve-note"
          value={note}
          placeholder="e.g. added revenue/net with the refund exclusion"
          onValueChange={setNote}
        />
      </FormGroup>
      <p>Recorded on the report, so the next reader of the same question sees the answer.</p>
    </DialogShell>
  )
}
