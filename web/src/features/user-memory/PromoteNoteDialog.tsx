import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Note, StateView } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { autopilotOn } from '../improvement/autopilot'

export const MAX_STATEMENT = 600

export type PromotionDraftResult = { statement?: string | null; reason?: string | null }

export interface PromoteNoteDialogProps {
  noteId: string
  noteText: string
  leavesNotes: boolean
  loadDraft: () => Promise<PromotionDraftResult>
  busy: boolean
  error?: string
  onCancel: () => void
  onSubmit: (statement: string) => void
}

const STATEMENT_ID = 'promote-note-statement'

export function PromoteNoteDialog({
  noteId,
  noteText,
  leavesNotes,
  loadDraft,
  busy,
  error,
  onCancel,
  onSubmit,
}: PromoteNoteDialogProps) {
  const draft = useQuery({
    queryKey: ['promotion-draft', noteId],
    queryFn: loadDraft,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
    meta: { errorShownInline: true },
  })
  const [edited, setEdited] = useState<string | null>(null)
  const statement = edited ?? draft.data?.statement ?? ''
  const text = statement.trim()
  const tooLong = text.length > MAX_STATEMENT
  const ready = draft.isSuccess || draft.isError
  const drafted = Boolean(draft.data?.statement)
  const agnesChecks = leavesNotes && autopilotOn()

  return (
    <DialogShell
      open
      title={agnesChecks ? 'Send to the Brain' : 'Suggest for everyone'}
      body={
        agnesChecks
          ? 'Only the statement below goes to the Brain. Agnes checks it within a few minutes and either adds it for everyone or turns it down. The note leaves your notes once you send it.'
          : leavesNotes
            ? "Only the statement below goes to your organization's reviewers. The note leaves your notes once you send it."
            : "Only the statement below goes to your organization's reviewers. Your note stays as it is, and you can withdraw the suggestion while it waits."
      }
      initialFocusId={STATEMENT_ID}
      error={error}
      onDismiss={onCancel}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={busy || draft.isPending}
            disabledReason={
              text === ''
                ? 'Write the statement first.'
                : tooLong
                  ? `Keep it under ${MAX_STATEMENT} characters.`
                  : undefined
            }
            onClick={() => onSubmit(text)}
          >
            {busy ? 'Sending…' : agnesChecks ? 'Send to the Brain' : 'Send for review'}
          </Button>
        </>
      }
    >
      <p className="tw:text-xs tw:text-muted-foreground">Your note: {noteText}</p>
      {!ready ? (
        <StateView state="loading" message="Drafting a version for everyone…" />
      ) : (
        <>
          {!drafted && (
            <Note tone="neutral">
              Couldn't draft a version for everyone. Write one yourself: only what everyone in your
              organization should know, without names or details about you.
            </Note>
          )}
          <FormGroup>
            <Label htmlFor={STATEMENT_ID}>Statement for everyone</Label>
            <Textarea
              id={STATEMENT_ID}
              value={statement}
              onValueChange={setEdited}
              minRows={3}
              maxRows={10}
            />
            {tooLong ? (
              <FormGroup.Error>
                Keep it under {MAX_STATEMENT} characters ({text.length} now).
              </FormGroup.Error>
            ) : (
              <FormGroup.Help>
                {text.length} / {MAX_STATEMENT}
              </FormGroup.Help>
            )}
          </FormGroup>
        </>
      )}
    </DialogShell>
  )
}
