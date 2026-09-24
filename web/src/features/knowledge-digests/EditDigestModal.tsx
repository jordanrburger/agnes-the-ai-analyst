import { useEffect, useRef, useState } from 'react'
import type { Collection, DigestDetail, DigestFormValues } from './types'

const CREATE_SUB =
  'Define a digest — standing instructions plus the source collections it draws from. The scheduler regenerates it whenever a source changes.'
const EDIT_SUB = "Slug is immutable — it's already the filename on every analyst laptop."

interface Props {
  open: boolean
  editing: DigestDetail | null
  collections: Collection[]
  saving: boolean
  onClose: () => void
  onSave: (values: DigestFormValues) => void
}

export function EditDigestModal({ open, editing, collections, saving, onClose, onSave }: Props) {
  const [values, setValues] = useState<DigestFormValues>({
    title: '',
    slug: '',
    instructions: '',
    source_corpus_ids: [],
  })
  const titleRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    setValues({
      title: editing?.title ?? '',
      slug: editing?.slug ?? '',
      instructions: editing?.instructions ?? '',
      source_corpus_ids: editing?.source_corpus_ids ?? [],
    })
    titleRef.current?.focus()
  }, [open, editing])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  // Backdrop click dismisses, exactly as the legacy page's global handler does
  // (`if (e.target === el) el.classList.remove("is-open")`) — a click that lands
  // on the card itself must not close the modal.
  return (
    <div
      className={'modal-backdrop' + (open ? ' is-open' : '')}
      id="edit-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="edit-modal-title"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div className="modal-card">
        <h3 id="edit-modal-title">{editing ? 'Edit digest' : 'New digest'}</h3>
        <p className="sub" id="edit-modal-sub">
          {editing ? EDIT_SUB : CREATE_SUB}
        </p>
        <label htmlFor="kd-title">Title</label>
        <input
          id="kd-title"
          ref={titleRef}
          type="text"
          placeholder="e.g. Architecture overview"
          required
          autoComplete="off"
          value={values.title}
          onChange={(e) => setValues({ ...values, title: e.target.value })}
        />
        <label htmlFor="kd-slug">Slug</label>
        <input
          id="kd-slug"
          type="text"
          placeholder="e.g. architecture-overview"
          disabled={!!editing}
          autoComplete="off"
          value={values.slug}
          onChange={(e) => setValues({ ...values, slug: e.target.value })}
        />
        <div className="help">
          Lowercase letters, digits, <code>-</code>/<code>_</code>. Becomes{' '}
          <code>.claude/rules/ka_&lt;slug&gt;.md</code> on every analyst laptop — immutable after
          creation.
        </div>
        <label htmlFor="kd-instructions">Standing instructions</label>
        <textarea
          id="kd-instructions"
          placeholder="What should this digest maintain and how?"
          autoComplete="off"
          value={values.instructions}
          onChange={(e) => setValues({ ...values, instructions: e.target.value })}
        />
        <label htmlFor="kd-sources">Source collections</label>
        <select
          id="kd-sources"
          multiple
          value={values.source_corpus_ids}
          onChange={(e) =>
            setValues({
              ...values,
              source_corpus_ids: Array.from(e.target.selectedOptions, (o) => o.value),
            })
          }
        >
          {collections.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name || c.slug || c.id}
            </option>
          ))}
        </select>
        <div className="help">
          Hold Cmd/Ctrl to select multiple. The digest regenerates when any selected collection's
          content changes.
        </div>
        <div className="modal-actions">
          <button
            type="button"
            className="btn btn-secondary"
            data-close-modal="edit-modal"
            onClick={onClose}
          >
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            id="confirm-save-btn"
            disabled={saving}
            onClick={() => onSave(values)}
          >
            Save
          </button>
        </div>
      </div>
    </div>
  )
}
