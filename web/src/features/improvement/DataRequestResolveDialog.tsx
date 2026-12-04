import { Button, FormGroup, Label, RadioGroup, Select, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import type { DataRequest, DataRequestResolution } from './api'
import { useBrand } from '../../brand'

type Resolution = DataRequestResolution['resolution']

export function tableIdsOf(text: string): string[] {
  return [
    ...new Set(
      text
        .split(/[\n,]/)
        .map((id) => id.trim())
        .filter(Boolean),
    ),
  ]
}

export function resolutionBody(
  resolution: Resolution,
  note: string,
  tables: string,
  duplicateOf: string,
): DataRequestResolution {
  return {
    resolution,
    note: note.trim(),
    table_ids: resolution === 'added' ? tableIdsOf(tables) : [],
    duplicate_of: resolution === 'duplicate' ? duplicateOf : '',
  }
}

export interface DataRequestResolveDialogProps {
  request: DataRequest | null
  others: DataRequest[]
  busy: boolean
  onCancel: () => void
  onResolve: (body: DataRequestResolution) => void
}

export function DataRequestResolveDialog({
  request,
  others,
  busy,
  onCancel,
  onResolve,
}: DataRequestResolveDialogProps) {
  const brand = useBrand()
  const [resolution, setResolution] = useState<Resolution>('added')
  const [note, setNote] = useState('')
  const [tables, setTables] = useState('')
  const [duplicateOf, setDuplicateOf] = useState('')
  useEffect(() => {
    if (!request) return
    setResolution('added')
    setNote('')
    setTables('')
    setDuplicateOf('')
  }, [request])

  const candidates = others.filter((other) => other.id !== request?.id)
  const ready =
    resolution === 'declined'
      ? note.trim() !== ''
      : resolution === 'duplicate'
        ? candidates.some((other) => other.id === duplicateOf)
        : true

  return (
    <DialogShell
      open={request !== null}
      title="Resolve this data request"
      body={request?.what}
      initialFocusId="imp-data-request-resolution"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onResolve(resolutionBody(resolution, note, tables, duplicateOf))}
            disabled={busy}
            disabledReason={ready ? undefined : 'Fill in what this resolution needs.'}
          >
            {busy ? 'Resolving…' : 'Resolve'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label id="imp-data-request-resolution">Resolution</Label>
        <RadioGroup<Resolution>
          variant="radio-block"
          aria-labelledby="imp-data-request-resolution"
          value={resolution}
          onValueChange={setResolution}
        >
          <RadioGroup.Item value="added" description={`The data is in ${brand.full} now.`}>
            Added
          </RadioGroup.Item>
          <RadioGroup.Item
            value="duplicate"
            description="Another open request asks for the same data."
            disabled={candidates.length === 0}
          >
            Duplicate
          </RadioGroup.Item>
          <RadioGroup.Item value="declined" description="The data will not be brought in.">
            Declined
          </RadioGroup.Item>
        </RadioGroup>
      </FormGroup>
      {resolution === 'added' && (
        <FormGroup>
          <Label htmlFor="imp-data-request-tables">Tables added (optional)</Label>
          <Textarea
            id="imp-data-request-tables"
            value={tables}
            onValueChange={setTables}
            maxLength={4000}
            disabled={busy}
          />
          <FormGroup.Help>Table ids, separated by commas or new lines.</FormGroup.Help>
        </FormGroup>
      )}
      {resolution === 'duplicate' && (
        <FormGroup>
          <Label htmlFor="imp-data-request-duplicate">Same as</Label>
          <Select
            id="imp-data-request-duplicate"
            placeholder="Choose an open request"
            items={candidates.map((other) => ({ value: other.id, label: other.what }))}
            value={duplicateOf}
            onValueChange={(value) => setDuplicateOf(String(value))}
          />
        </FormGroup>
      )}
      <FormGroup>
        <Label htmlFor="imp-data-request-note">
          {resolution === 'declined' ? 'Note' : 'Note (optional)'}
        </Label>
        <Textarea
          id="imp-data-request-note"
          value={note}
          onValueChange={setNote}
          maxLength={2000}
          disabled={busy}
        />
        <FormGroup.Help>
          The people who reported it see this note when you add or decline it.
        </FormGroup.Help>
      </FormGroup>
    </DialogShell>
  )
}
