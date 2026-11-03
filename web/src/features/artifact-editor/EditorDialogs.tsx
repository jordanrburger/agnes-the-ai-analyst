import { Button, FileUpload, FormGroup, Label, Textarea } from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { useEffect, useRef, useState } from 'react'
import { GroupHeading, ListRow, ListSearch, Note } from '../../patterns'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from '../../patterns/quickFilter'
import { DialogShell } from '../../patterns/DialogShell'
import { IMAGE_TYPES, prepareImage } from './images'
import { formulaProblem, normalizeFormula } from './math'
import { renderMath, texProblem } from './mathView'
import { describeLink, pageHref, pageLinkId, type LinkTarget } from './pageLinks'

const SAFE_LINK = /^(?:https?:|mailto:|tel:|\/|#)/i

export function normalizeLink(raw: string): string | null {
  const value = raw.trim()
  if (!value) return null
  if (/^agnes-page:/i.test(value)) return pageLinkId(value) ? value : null
  const withScheme =
    /^[a-z][a-z0-9+.-]*:/i.test(value) || /^[/#]/.test(value) ? value : `https://${value}`
  return SAFE_LINK.test(withScheme) ? withScheme : null
}

export function LinkDialog({
  initial,
  targets,
  onApply,
  onRemove,
  onClose,
}: {
  initial: string
  targets: readonly LinkTarget[]
  onApply: (href: string, label?: string) => void
  onRemove: () => void
  onClose: () => void
}) {
  const [value, setValue] = useState(initial)
  const [error, setError] = useState<string | undefined>()
  const apply = () => {
    const href = normalizeLink(value)
    if (!href) {
      setError('Enter a web address that starts with http, https, mailto or tel.')
      return
    }
    onApply(href)
  }
  const [term, setTerm] = useState('')
  const current = describeLink(initial, targets)
  const shown = targets.filter((target) => matchesAllTerms(target.title, term))
  return (
    <DialogShell
      open
      title="Link"
      onDismiss={onClose}
      initialFocusId="editor-link-url"
      error={error}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          {initial && (
            <Button type="button" variant="secondary" onClick={onRemove}>
              Remove link
            </Button>
          )}
          <Button type="button" variant="primary" onClick={apply}>
            Apply
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="editor-link-url">Web address</Label>
        <FormGroup.TextInput
          id="editor-link-url"
          value={value}
          placeholder="https://example.com"
          autoComplete="off"
          onValueChange={(next) => {
            setValue(next)
            setError(undefined)
          }}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              apply()
            }
          }}
        />
      </FormGroup>
      {current && <Note tone="neutral">{current}</Note>}
      <GroupHeading label="Link to a page" />
      <div>
        {targets.length > QUICK_FILTER_THRESHOLD && (
          <ListSearch
            count={targets.length}
            noun={{ one: 'page', other: 'pages' }}
            value={term}
            onChange={setTerm}
          />
        )}
        {shown.length === 0 && <Note tone="neutral">No page matches.</Note>}
        {shown.map((target) => (
          <ListRow
            key={target.id}
            title={target.title}
            selected={initial === pageHref(target.id)}
            onClick={() => onApply(pageHref(target.id), target.title)}
          />
        ))}
      </div>
    </DialogShell>
  )
}

export function ImageDialog({
  onInsert,
  onClose,
}: {
  onInsert: (image: { src: string; alt: string }) => void
  onClose: () => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [alt, setAlt] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const insert = async () => {
    if (!file) {
      setError('Choose an image first.')
      return
    }
    setBusy(true)
    const prepared = await prepareImage(file)
    setBusy(false)
    if ('error' in prepared) {
      setError(prepared.error)
      return
    }
    onInsert({ src: prepared.src, alt: alt.trim() || prepared.alt })
  }
  return (
    <DialogShell
      open
      title="Add an image"
      body="The image is saved inside the document. Large images are shrunk."
      onDismiss={onClose}
      error={error}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" variant="primary" disabled={busy} onClick={() => void insert()}>
            {busy ? 'Adding…' : 'Add image'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="editor-image-file">Image</Label>
        <FileUpload
          accept={Object.fromEntries(IMAGE_TYPES.map((type) => [type, []]))}
          multiple={false}
          maxFiles={1}
          onFilesChange={(files) => {
            setFile(files[0] ?? null)
            setError(undefined)
          }}
          onFilesRejected={() => {
            setFile(null)
            setError('Only PNG, JPEG, GIF and WebP images can be added.')
          }}
        >
          <FileUpload.DropZone inputId="editor-image-file" aria-label="Image to add">
            <Upload aria-hidden className="tw:size-8 tw:text-muted-foreground" />
            <p className="tw:m-0 tw:text-sm">
              <strong>Drop an image here</strong> or click to choose
            </p>
          </FileUpload.DropZone>
          <FileUpload.FileList files={file ? [file] : []} onRemove={() => setFile(null)} />
        </FileUpload>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="editor-image-alt">Description for people who cannot see it</Label>
        <FormGroup.TextInput
          id="editor-image-alt"
          value={alt}
          autoComplete="off"
          onValueChange={setAlt}
        />
      </FormGroup>
    </DialogShell>
  )
}

export function FormulaDialog({
  initial,
  kind,
  insideTable,
  insideOrdered,
  onApply,
  onRemove,
  onClose,
}: {
  initial: string
  kind: 'inline' | 'block'
  insideTable: boolean
  insideOrdered: boolean
  onApply: (raw: string) => void
  onRemove: (() => void) | null
  onClose: () => void
}) {
  const [value, setValue] = useState(initial)
  const [error, setError] = useState<string | undefined>()
  const preview = useRef<HTMLDivElement | null>(null)
  const block = kind === 'block'
  const normalized = normalizeFormula(value, block)
  const typesetting = normalized ? texProblem(normalized) : null
  useEffect(() => {
    if (preview.current) renderMath(preview.current, normalized || '$\\,$')
  }, [normalized])
  const apply = () => {
    if (initial && value === initial) {
      onClose()
      return
    }
    const problem = formulaProblem(normalized, insideTable, block, insideOrdered)
    if (problem) {
      setError(problem)
      return
    }
    onApply(normalized)
  }
  return (
    <DialogShell
      open
      title={block ? 'Formula on its own line' : 'Formula in text'}
      body="Write the formula in TeX, for example x^2 + y^2. Dollar signs are added for you."
      onDismiss={onClose}
      initialFocusId="editor-formula-source"
      error={error}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          {onRemove && (
            <Button type="button" variant="secondary" onClick={onRemove}>
              Remove formula
            </Button>
          )}
          <Button
            type="button"
            variant="primary"
            disabled={!normalized}
            disabledReason={normalized ? undefined : 'Write a formula first.'}
            onClick={apply}
          >
            Apply
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="editor-formula-source">Formula</Label>
        <Textarea
          id="editor-formula-source"
          value={value}
          minRows={2}
          maxRows={8}
          onValueChange={(next) => {
            setValue(next)
            setError(undefined)
          }}
        />
      </FormGroup>
      <div ref={preview} aria-label="Preview" aria-live="polite" />
      {typesetting && (
        <FormGroup.Help role="status">Cannot be typeset yet: {typesetting}</FormGroup.Help>
      )}
    </DialogShell>
  )
}
