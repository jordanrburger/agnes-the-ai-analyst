import { Label } from '@keboola/design'
import { MarkdownEditor } from '@keboola/design/markdown-editor'
import { useEffect, useRef } from 'react'
import { sameOriginImageRenderer } from '../../patterns/markdown'

export interface IssueCommentEditorProps {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  placeholder: string
  maxLength: number
}

export function IssueCommentEditor({
  id,
  label,
  value,
  onChange,
  onSubmit,
  placeholder,
  maxLength,
}: IssueCommentEditorProps) {
  const frame = useRef<HTMLDivElement>(null)
  const labelId = `${id}-label`
  const countId = `${id}-count`
  const over = value.length > maxLength
  const editable = () => frame.current?.querySelector<HTMLElement>('[contenteditable]') ?? null

  useEffect(() => {
    const box = frame.current?.querySelector<HTMLElement>('[contenteditable]')
    if (!box) return
    box.id = id
    box.setAttribute('aria-labelledby', labelId)
    box.setAttribute('aria-describedby', countId)
    box.setAttribute('aria-invalid', String(over))
  }, [id, labelId, countId, over])

  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <Label id={labelId} htmlFor={id} onClick={() => editable()?.focus()}>
        {label}
      </Label>
      <div ref={frame}>
        <MarkdownEditor
          value={value}
          onChange={onChange}
          onSave={onSubmit}
          placeholder={placeholder}
          showToolbar
          toolbarMode="fixed"
          autoLink
          pasteMarkdown
          imageRenderer={sameOriginImageRenderer}
          className={`tw:rounded-md tw:border tw:border-solid ${over ? 'tw:border-destructive' : 'tw:border-input'}`}
          minRows={3}
        />
      </div>
      <span
        id={countId}
        className={`tw:self-end tw:text-xs tw:tabular-nums ${over ? 'tw:text-destructive' : 'tw:text-muted-foreground'}`}
      >
        {value.length} / {maxLength}
      </span>
      <span role="status" className="tw:sr-only">
        {over ? `Comment is over the ${maxLength} character limit.` : ''}
      </span>
    </div>
  )
}
