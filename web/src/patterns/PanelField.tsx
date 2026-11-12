import { Textarea } from '@keboola/design'
import { Pencil } from '@keboola/design/icons'
import { useEffect, useRef, useState, type ReactNode } from 'react'

export function PanelField({
  label,
  htmlFor,
  hint,
  children,
}: {
  label: string
  htmlFor?: string
  hint?: string
  children: ReactNode
}) {
  return (
    <div className="agent-panel-field">
      {htmlFor ? (
        <label className="agent-panel-field__label" htmlFor={htmlFor}>
          {label}
        </label>
      ) : (
        <span className="agent-panel-field__label">{label}</span>
      )}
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
}: {
  id: string
  label: string
  value: string
  placeholder: string
  lines: { min: number; max: number }
  tone: 'lead' | 'body'
  onSave: (value: string) => Promise<unknown>
  onEditingChange?: (editing: boolean) => void
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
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
    button.current?.focus()
  }, [editing])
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
  return (
    <div className="agent-panel-field">
      {editing ? (
        <>
          <label className="agent-panel-field__label" htmlFor={id}>
            {label}
          </label>
          <Textarea
            id={id}
            value={draft ?? value}
            placeholder={placeholder}
            minRows={lines.min}
            maxRows={lines.max}
            disabled={saving}
            onValueChange={setDraft}
            onValueBlur={commit}
            onKeyDown={(event) => {
              if (event.key !== 'Escape') return
              cancelled.current = true
              close(true)
            }}
          />
        </>
      ) : (
        <>
          <span className="agent-panel-field__label" aria-hidden>
            {label}
          </span>
          <button
            ref={button}
            type="button"
            id={id}
            className="agent-panel-field__value"
            data-tone={tone}
            data-empty={text ? undefined : ''}
            aria-label={`Edit ${label}`}
            aria-describedby={`${id}-text`}
            onClick={() => {
              cancelled.current = false
              setEditing(true)
            }}
          >
            <span id={`${id}-text`}>{text || placeholder}</span>
            <Pencil aria-hidden size={14} className="agent-panel-field__edit" />
          </button>
        </>
      )}
    </div>
  )
}
