import { DropdownMenu } from '@keboola/design'
import { ArrowUp, FileSpreadsheet, FileText, Plus, Square, X } from '@keboola/design/icons'
import {
  forwardRef,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import { readableFileName } from './fileName'
import { AiBeam } from './motion'
import './Composer.css'
import { formatBytes } from './numberFormat'

const LINE = 20

export const composerShellClass = 'composer-shell'
const PAD = 20

export interface ComposerMenuItem {
  id: string
  label: string
  hint?: string
  icon?: ReactNode
  accept?: string
  startsGroup?: boolean
  onSelect: () => void
}

export interface ComposerProps {
  label: string
  placeholder: string
  value: string
  onChange: (value: string) => void
  onSubmit: (text: string) => void
  busy?: boolean
  onStop?: () => void
  addMenu?: ComposerMenuItem[]
  addLabel?: string
  tools?: ReactNode
  actions?: ReactNode
  trailing?: ReactNode
  above?: ReactNode
  lead?: ReactNode
  onFiles?: (files: File[]) => void
  disabled?: boolean
  sendDisabled?: boolean
  hint?: ReactNode
  maxRows?: number
  size?: 'regular' | 'large'
  footer?: ReactNode
  hasAttachments?: boolean
  attachments?: ComposerAttachment[]
  onRemoveAttachment?: (id: string) => void
  glowOnHover?: boolean
}

export interface ComposerAttachment {
  id: string
  name: string
  size?: number
  type?: string
  previewUrl?: string
}

const DATA_EXT = new Set(['csv', 'tsv', 'parquet', 'xlsx', 'xls', 'json'])

function extOf(name: string) {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : ''
}

export function fileSize(bytes: number | undefined) {
  return bytes === undefined ? '' : formatBytes(bytes)
}

function fileTone(item: ComposerAttachment) {
  const ext = extOf(item.name)
  if (item.previewUrl || item.type?.startsWith('image/')) return 'image'
  if (DATA_EXT.has(ext)) return 'data'
  return 'doc'
}

export function ComposerAttachments({
  items,
  onRemove,
}: {
  items: ComposerAttachment[]
  onRemove: (id: string) => void
}) {
  if (items.length === 0) return null
  return (
    <ul className="composer__files" aria-label="Attached files">
      {items.map((item) => {
        const ext = extOf(item.name)
        const meta = [ext.toUpperCase(), fileSize(item.size)].filter(Boolean).join(' · ')
        const tone = fileTone(item)
        return (
          <li key={item.id} className="composer__file" data-tone={tone}>
            <span className="composer__file-mark" aria-hidden>
              {item.previewUrl ? (
                <img src={item.previewUrl} alt="" />
              ) : tone === 'data' ? (
                <FileSpreadsheet size={16} />
              ) : (
                <FileText size={16} />
              )}
            </span>
            <span className="composer__file-text">
              <span className="composer__file-name" title={item.name}>
                {readableFileName(item.name)}
              </span>
              {meta && <span className="composer__file-meta">{meta}</span>}
            </span>
            <button
              type="button"
              className="composer__file-remove"
              aria-label={`Remove ${readableFileName(item.name)}`}
              onClick={() => onRemove(item.id)}
            >
              <X aria-hidden size={12} />
            </button>
          </li>
        )
      })}
    </ul>
  )
}

export interface ComposerHandle {
  focus: () => void
}

export const Composer = forwardRef<ComposerHandle, ComposerProps>(function Composer(
  {
    label,
    placeholder,
    value,
    onChange,
    onSubmit,
    busy = false,
    onStop,
    addMenu,
    addLabel = 'Add to this message',
    tools,
    actions,
    trailing,
    above,
    lead,
    onFiles,
    disabled = false,
    sendDisabled = false,
    hint,
    maxRows = 8,
    size = 'regular',
    footer,
    hasAttachments = false,
    attachments = [],
    onRemoveAttachment,
    glowOnHover = false,
  },
  ref,
) {
  const input = useRef<HTMLTextAreaElement | null>(null)
  const [focused, setFocused] = useState(false)
  const [hovered, setHovered] = useState(false)
  const [dragging, setDragging] = useState(false)
  useImperativeHandle(ref, () => ({ focus: () => input.current?.focus() }), [])

  useLayoutEffect(() => {
    const el = input.current
    if (!el) return
    el.style.height = 'auto'
    if (el.scrollHeight === 0) return
    el.style.height = `${Math.min(el.scrollHeight, LINE * maxRows + PAD)}px`
  }, [value, maxRows])

  const text = value.trim()
  const hintId = useId()
  const showHint = Boolean(hint) && sendDisabled && !busy && value.trim().length > 0
  const withFiles = attachments.length > 0
  const canSend =
    (text.length > 0 || hasAttachments || withFiles) && !busy && !disabled && !sendDisabled

  const submit = (event?: FormEvent) => {
    event?.preventDefault()
    if (canSend) onSubmit(text)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
    event.preventDefault()
    submit()
  }

  const takeFiles = (list: FileList | null | undefined) => {
    const files = list ? [...list] : []
    if (files.length && onFiles) onFiles(files)
    return files.length > 0
  }

  const onPaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    if (onFiles && takeFiles(event.clipboardData?.files)) event.preventDefault()
  }

  const onDrop = (event: DragEvent<HTMLFormElement>) => {
    setDragging(false)
    if (onFiles && takeFiles(event.dataTransfer?.files)) event.preventDefault()
  }

  return (
    <div
      className={`composer composer--${size}`}
      data-footer={footer ? '' : undefined}
      onPointerEnter={(event) => event.pointerType === 'mouse' && setHovered(true)}
      onPointerLeave={() => setHovered(false)}
    >
      {above ? <div className="composer__above">{above}</div> : null}
      <AiBeam
        active={busy}
        ready={!busy && !disabled && (focused || (glowOnHover && hovered) || value.length > 0)}
        radius={withFiles ? 22 : size === 'large' ? 30 : 26}
      >
        <form
          className="composer__box"
          data-dragging={dragging ? '' : undefined}
          data-disabled={disabled ? '' : undefined}
          data-files={withFiles ? '' : undefined}
          onSubmit={submit}
          onDragOver={(event) => {
            if (!onFiles) return
            event.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          {withFiles && onRemoveAttachment ? (
            <ComposerAttachments items={attachments} onRemove={onRemoveAttachment} />
          ) : null}
          {addMenu && addMenu.length > 0 ? (
            <DropdownMenu>
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  className="composer__icon"
                  aria-label={addLabel}
                  disabled={disabled}
                >
                  <Plus aria-hidden size={18} />
                </button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Content align="start" side="top" className="composer__menu">
                {addMenu.map((item, index) => [
                  item.startsGroup && index > 0 ? (
                    <DropdownMenu.Separator key={`${item.id}-separator`} />
                  ) : null,
                  item.hint ? (
                    <DropdownMenu.Item key={item.id} onSelect={item.onSelect}>
                      <span className="composer__menu-item">
                        {item.icon ? (
                          <span className="composer__menu-icon" aria-hidden>
                            {item.icon}
                          </span>
                        ) : null}
                        <span className="composer__menu-text">
                          <span className="composer__menu-label">{item.label}</span>
                          {item.hint ? (
                            <span className="composer__menu-hint">{item.hint}</span>
                          ) : null}
                        </span>
                      </span>
                    </DropdownMenu.Item>
                  ) : (
                    <DropdownMenu.Item key={item.id} icon={item.icon} onSelect={item.onSelect}>
                      {item.label}
                    </DropdownMenu.Item>
                  ),
                ])}
              </DropdownMenu.Content>
            </DropdownMenu>
          ) : lead ? (
            <span className="composer__lead" aria-hidden>
              {lead}
            </span>
          ) : null}
          {tools}
          <textarea
            ref={input}
            className="composer__input"
            rows={1}
            aria-label={label}
            aria-describedby={showHint ? hintId : undefined}
            placeholder={placeholder}
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value)}
            onKeyDown={onKeyDown}
            onPaste={onPaste}
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
          />
          {actions}
          {busy && onStop ? (
            <button
              type="button"
              className="composer__send composer__send--stop"
              aria-label="Stop"
              onClick={onStop}
            >
              <Square aria-hidden size={14} />
            </button>
          ) : (
            <button
              type="submit"
              className="composer__send"
              aria-label={busy ? 'Working' : 'Send'}
              disabled={!canSend}
            >
              <ArrowUp aria-hidden size={18} />
            </button>
          )}
          {trailing}
        </form>
        {footer ? <div className="composer__footer">{footer}</div> : null}
      </AiBeam>
      {showHint ? (
        <p id={hintId} className="composer__hint" role="status">
          {hint}
        </p>
      ) : null}
    </div>
  )
})
