import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { EditorSelection, EditorState, type Extension } from '@codemirror/state'
import { EditorView, keymap, placeholder as placeholderText } from '@codemirror/view'
import { Button, Label, Textarea, Tooltip, isMac } from '@keboola/design'
import {
  Bold,
  Code,
  Italic,
  Link,
  List,
  ListOrdered,
  SquareCode,
  TextQuote,
} from '@keboola/design/icons'
import { useEffect, useLayoutEffect, useRef, useState, type ComponentType } from 'react'
import { EDITOR_ACTIONS, type EditorAction, type EditorActionId, editFor } from './editorEdits'
import { livePreview } from './markerDecorations'

const ICONS: Record<
  EditorActionId,
  ComponentType<{ 'aria-hidden'?: boolean; className?: string }>
> = {
  bold: Bold,
  italic: Italic,
  code: Code,
  link: Link,
  bullet: List,
  number: ListOrdered,
  quote: TextQuote,
  fence: SquareCode,
}

const FLASH_MS = 900

const editorTheme = EditorView.theme({
  '&': {
    border: '1px solid var(--ds-border)',
    borderRadius: 'var(--radius-md)',
    backgroundColor: 'var(--ds-surface)',
    color: 'var(--ds-text-primary)',
    fontSize: 'var(--text-sm)',
  },
  '&.cm-focused': {
    outline: 'var(--ds-focus-outline)',
    outlineOffset: 'var(--ds-focus-outline-offset)',
    borderColor: 'var(--ds-primary)',
  },
  '.cm-scroller': {
    fontFamily: 'inherit',
    lineHeight: '1.5',
    minHeight: '4.5em',
    maxHeight: '320px',
    overflow: 'auto',
  },
  '.cm-content': { padding: '8px 10px' },
  '.cm-placeholder': { color: 'var(--ds-text-muted)' },
})

export function hintFor(action: EditorAction, mac = isMac) {
  if (!action.key) return action.label
  return `${action.label} (${mac ? 'Cmd' : 'Ctrl'}+${action.key.toUpperCase()})`
}

export interface IssueCommentEditorProps {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  placeholder: string
  maxLength: number
}

export function IssueCommentEditor({
  id,
  label,
  value,
  onChange,
  placeholder,
  maxLength,
}: IssueCommentEditorProps) {
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<EditorView | null>(null)
  const extensions = useRef<Extension[]>([])
  const latest = useRef({ onChange, value })
  latest.current = { onChange, value }
  const flashTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const [broken, setBroken] = useState(false)
  const [length, setLength] = useState(value.length)
  const [full, setFull] = useState(false)
  const labelId = `${id}-label`

  const flash = () => {
    clearTimeout(flashTimer.current)
    setFull(true)
    flashTimer.current = setTimeout(() => setFull(false), FLASH_MS)
  }
  const flashRef = useRef(flash)
  flashRef.current = flash

  const run = (action: EditorAction) => {
    const current = view.current
    if (!current) return
    const { from, to } = current.state.selection.main
    const edit = editFor(action, current.state.doc.toString(), from, to)
    current.dispatch({
      changes: { from: edit.from, to: edit.to, insert: edit.insert },
      selection: EditorSelection.range(edit.selFrom, edit.selTo),
      scrollIntoView: true,
    })
    current.focus()
  }
  const runRef = useRef(run)
  runRef.current = run

  useLayoutEffect(() => {
    const parent = host.current
    if (!parent) return
    const shortcuts = EDITOR_ACTIONS.filter((action) => action.key).map((action) => ({
      key: `Mod-${action.key}`,
      run: () => {
        runRef.current(action)
        return true
      },
    }))
    try {
      extensions.current = [
        history(),
        keymap.of([...shortcuts, ...historyKeymap, ...defaultKeymap]),
        livePreview(),
        editorTheme,
        EditorView.lineWrapping,
        placeholderText(placeholder),
        EditorView.contentAttributes.of({
          id,
          'aria-labelledby': labelId,
        }),
        EditorState.transactionFilter.of((tr) => {
          if (!tr.docChanged || tr.newDoc.length <= maxLength) return tr
          flashRef.current()
          return []
        }),
        EditorView.updateListener.of((update) => {
          if (!update.docChanged) return
          const text = update.state.doc.toString()
          setLength(text.length)
          if (text !== latest.current.value) latest.current.onChange(text)
        }),
      ]
      view.current = new EditorView({
        state: EditorState.create({ doc: latest.current.value, extensions: extensions.current }),
        parent,
      })
    } catch (error) {
      console.warn('The comment editor could not be built; using a plain text box.', error)
      setBroken(true)
      return
    }
    return () => {
      view.current?.destroy()
      view.current = null
    }
  }, [id, labelId, maxLength, placeholder])

  useEffect(() => {
    const current = view.current
    if (!current) return
    const doc = current.state.doc.toString()
    if (doc === value) return
    if (!value && !doc) return
    current.setState(EditorState.create({ doc: value, extensions: extensions.current }))
    setLength(value.length)
  }, [value])

  useEffect(() => () => clearTimeout(flashTimer.current), [])

  if (broken) {
    return (
      <>
        <Label htmlFor={id}>{label}</Label>
        <Textarea
          id={id}
          value={value}
          onValueChange={onChange}
          placeholder={placeholder}
          maxLength={maxLength}
        />
      </>
    )
  }

  return (
    <>
      <Label id={labelId} htmlFor={id} onClick={() => view.current?.focus()}>
        {label}
      </Label>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <div className="tw:flex tw:items-center tw:gap-0.5">
          <div role="toolbar" aria-label="Formatting" className="tw:flex tw:items-center">
            {EDITOR_ACTIONS.map((action) => {
              const Icon = ICONS[action.id]
              const hint = hintFor(action)
              return (
                <Tooltip key={action.id} tooltip={hint} triggerAsChild>
                  <Button
                    type="button"
                    variant="invisible"
                    size="icon-xs"
                    aria-label={hint}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => run(action)}
                  >
                    <Icon aria-hidden className="tw:size-3.5" />
                  </Button>
                </Tooltip>
              )
            })}
          </div>
          <span
            className={`tw:ml-auto tw:text-xs tw:tabular-nums ${full ? 'tw:text-destructive' : 'tw:text-muted-foreground'}`}
          >
            {length} / {maxLength}
          </span>
          <span role="status" className="tw:sr-only">
            {full ? `Comment is at the ${maxLength} character limit.` : ''}
          </span>
        </div>
        <div ref={host} />
      </div>
    </>
  )
}
