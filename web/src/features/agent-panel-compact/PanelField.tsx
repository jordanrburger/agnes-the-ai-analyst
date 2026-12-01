import { Textarea } from '@keboola/design'
import { Pencil } from '@keboola/design/icons'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { IconButton } from '../../patterns/IconButton'

export function PanelField({
  label,
  labelId,
  hint,
  children,
}: {
  label: string
  labelId?: string
  hint?: string
  children: ReactNode
}) {
  return (
    <div className="agent-panel-field">
      <span className="agent-panel-field__label" id={labelId}>
        {label}
      </span>
      {children}
      {hint ? <span className="agent-panel-field__hint">{hint}</span> : null}
    </div>
  )
}

export function EditableText({
  id,
  label,
  value,
  placeholder,
  lines,
  tone,
  onSave,
  onEditingChange,
  singleLine = false,
}: {
  id: string
  label: string
  value: string
  placeholder: string
  lines: { min: number; max: number }
  tone: 'lead' | 'body'
  onSave: (value: string) => Promise<unknown>
  onEditingChange?: (editing: boolean) => void
  singleLine?: boolean
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const edit = useRef<HTMLButtonElement>(null)
  const refocus = useRef(false)
  const cancelled = useRef(false)
  useEffect(() => {
    onEditingChange?.(editing)
  }, [editing, onEditingChange])
  useEffect(() => {
    if (!editing) return
    const field = document.getElementById(id)
    if (!(field instanceof HTMLTextAreaElement)) return
    field.focus()
    field.setSelectionRange(field.value.length, field.value.length)
  }, [editing, id])
  useEffect(() => {
    if (editing || !refocus.current) return
    refocus.current = false
    edit.current?.focus()
  }, [editing])
  const open = () => {
    cancelled.current = false
    setEditing(true)
  }
  const close = (returnFocus = false) => {
    refocus.current = returnFocus
    setDraft(null)
    setEditing(false)
  }
  const commit = () => {
    if (cancelled.current) return
    const next = draft?.trim()
    if (next === undefined || next === value.trim()) {
      close()
      return
    }
    setSaving(true)
    void onSave(next)
      .then(
        () => close(),
        () => undefined,
      )
      .finally(() => setSaving(false))
  }
  const text = value.trim()
  const labelId = `${id}-label`
  return (
    <PanelField label={label} labelId={labelId}>
      {editing ? (
        <Textarea
          id={id}
          aria-labelledby={labelId}
          value={draft ?? value}
          placeholder={placeholder}
          minRows={lines.min}
          maxRows={lines.max}
          disabled={saving}
          onValueChange={(next) => setDraft(singleLine ? next.replace(/\s*\n\s*/g, ' ') : next)}
          onValueBlur={commit}
          onKeyDown={(event) => {
            if (singleLine && event.key === 'Enter' && !event.nativeEvent.isComposing) {
              event.preventDefault()
              commit()
              return
            }
            if (event.key !== 'Escape') return
            cancelled.current = true
            close(true)
          }}
        />
      ) : (
        <div
          className="agent-panel-field__value"
          data-tone={tone}
          data-empty={text ? undefined : ''}
        >
          <span>{text || placeholder}</span>
          <span className="agent-panel-field__edit">
            <IconButton
              ref={edit}
              label={`Edit ${label}`}
              variant="invisible"
              size="icon-sm"
              onClick={open}
            >
              <Pencil aria-hidden size={14} />
            </IconButton>
          </span>
        </div>
      )}
    </PanelField>
  )
}
