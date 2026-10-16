import { Button, Modal, MultiComboboxField, setSubmitError, useAppForm } from '@keboola/design'
import { z } from 'zod'
import type { Collection, DigestDetail, DigestFormValues } from './types'

const CREATE_SUB =
  'Define a digest — standing instructions plus the source collections it draws from. The scheduler regenerates it whenever a source changes.'
const EDIT_SUB = "Slug is immutable — it's already the filename on every analyst laptop."
const FORM_ID = 'edit-digest-form'

const requiredText = (message: string) => z.string().refine((v) => v.trim() !== '', message)
const TITLE = requiredText('Title is required')
const INSTRUCTIONS = requiredText('Instructions are required')
/** Mirrors the server's slug rule; checked on create only, the slug is immutable after. */
const SLUG = requiredText('Slug is required').refine(
  (v) => /^[a-z0-9][a-z0-9_-]{0,63}$/.test(v.trim()),
  'Use lowercase letters, digits, - and _ (start with a letter or digit, at most 64 characters)',
)

interface Props {
  open: boolean
  editing: DigestDetail | null
  collections: Collection[]
  saving: boolean
  onClose: () => void
  /** Rejects with the save error, which the form shows inline. */
  onSave: (values: DigestFormValues) => Promise<unknown>
}

export function EditDigestModal({ open, editing, collections, saving, onClose, onSave }: Props) {
  return (
    <Modal open={open} onOpenChange={(next) => !next && onClose()}>
      <Modal.Content size="medium" data-agnes-spa-portal="">
        <Modal.Header description={editing ? EDIT_SUB : CREATE_SUB}>
          {editing ? 'Edit digest' : 'New digest'}
        </Modal.Header>
        {open && (
          <DigestForm
            key={editing?.id ?? 'new'}
            editing={editing}
            collections={collections}
            saving={saving}
            onSave={onSave}
          />
        )}
      </Modal.Content>
    </Modal>
  )
}

function DigestForm({ editing, collections, saving, onSave }: Omit<Props, 'open' | 'onClose'>) {
  const labels = new Map(collections.map((c) => [c.id, c.name || c.slug || c.id]))
  const form = useAppForm({
    defaultValues: {
      title: editing?.title ?? '',
      slug: editing?.slug ?? '',
      instructions: editing?.instructions ?? '',
      source_corpus_ids: editing?.source_corpus_ids ?? [],
    } satisfies DigestFormValues,
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        await onSave({
          ...value,
          title: value.title.trim(),
          slug: value.slug.trim(),
          instructions: value.instructions.trim(),
        })
      } catch (error) {
        setSubmitError(
          formApi,
          'Save failed: ' + (error instanceof Error ? error.message : String(error)),
        )
      }
    },
  })

  return (
    <form.AppForm>
      <Modal.Body>
        <form.FormBody id={FORM_ID} aria-label={editing ? 'Edit digest' : 'New digest'}>
          <form.AppField name="title" validators={{ onSubmit: TITLE }}>
            {(field) => (
              <field.TextField
                label="Title"
                placeholder="e.g. Architecture overview"
                autoComplete="off"
              />
            )}
          </form.AppField>
          <form.AppField name="slug" validators={editing ? undefined : { onSubmit: SLUG }}>
            {(field) => (
              <field.TextField
                label="Slug"
                placeholder="e.g. architecture-overview"
                autoComplete="off"
                disabled={!!editing}
                help={
                  <>
                    Lowercase letters, digits, <code>-</code>/<code>_</code>. Becomes{' '}
                    <code>.claude/rules/ka_&lt;slug&gt;.md</code> on every analyst laptop —
                    immutable after creation.
                  </>
                }
              />
            )}
          </form.AppField>
          <form.AppField name="instructions" validators={{ onSubmit: INSTRUCTIONS }}>
            {(field) => (
              <field.TextareaField
                label="Standing instructions"
                placeholder="What should this digest maintain and how?"
                autoComplete="off"
              />
            )}
          </form.AppField>
          <form.AppField name="source_corpus_ids">
            {() => (
              <MultiComboboxField
                label="Source collections"
                items={collections.map((c) => c.id)}
                itemToStringLabel={(id) => labels.get(id) ?? id}
                placeholder="Search collections…"
                help="The digest regenerates when any selected collection's content changes."
              />
            )}
          </form.AppField>
          <form.SubmitErrorAlert />
        </form.FormBody>
      </Modal.Body>
      <Modal.Footer>
        <Modal.Close asChild>
          <Button variant="invisible">Cancel</Button>
        </Modal.Close>
        <form.Subscribe selector={(s) => s.isSubmitting}>
          {(isSubmitting) => (
            <Button type="submit" form={FORM_ID} disabled={saving || isSubmitting}>
              Save
            </Button>
          )}
        </form.Subscribe>
      </Modal.Footer>
    </form.AppForm>
  )
}
