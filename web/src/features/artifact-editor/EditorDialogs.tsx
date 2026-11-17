import { Button, FileUpload, FormGroup, Label, RadioGroup, Textarea } from '@keboola/design'
import { FileText, Play, Upload } from '@keboola/design/icons'
import { useEffect, useRef, useState } from 'react'
import { GroupHeading, ListRow, ListSearch, Note } from '../../patterns'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from '../../patterns/quickFilter'
import { DialogShell } from '../../patterns/DialogShell'
import { artifactEmbedsOn } from '../artifact-embeds/artifactEmbedsOn'
import { parseEmbedUrl } from '../artifact-embeds/embedUrl'
import { MEDIA_ACCEPT_TYPES } from './assets'
import { IMAGE_TYPES } from './images'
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

const EMBED_NAMES: Record<string, string> = {
  youtube: 'YouTube',
  vimeo: 'Vimeo',
  loom: 'Loom',
  figma: 'Figma',
  google_docs: 'Google Docs',
  google_sheets: 'Google Sheets',
}
const PLAYABLE = new Set(['youtube', 'vimeo', 'loom'])

function CardPreview({ provider }: { provider: string }) {
  const plays = PLAYABLE.has(provider)
  const Icon = plays ? Play : FileText
  return (
    <span
      aria-hidden
      className="tw:mt-2 tw:flex tw:items-center tw:gap-2 tw:py-2 tw:rounded-md tw:bg-muted tw:px-2.5 tw:text-xs tw:text-muted-foreground"
    >
      <span className="tw:flex tw:h-7 tw:w-10 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-sm tw:bg-primary tw:text-primary-foreground">
        <Icon className="tw:size-3.5" />
      </span>
      {`${EMBED_NAMES[provider] ?? 'Embed'} · ${plays ? 'Play' : 'Open'}`}
    </span>
  )
}

function shortAddress(href: string): string {
  const bare = href.replace(/^https?:\/\//i, '').replace(/^www\./i, '')
  return bare.length > 28 ? `${bare.slice(0, 27)}…` : bare
}

function LinkPreview({ href }: { href: string }) {
  return (
    <span
      aria-hidden
      className="tw:mt-2 tw:flex tw:min-w-0 tw:items-center tw:py-2 tw:rounded-md tw:bg-muted tw:px-2.5 tw:text-xs"
    >
      <span className="tw:truncate tw:text-primary tw:underline" title={href}>
        {shortAddress(href)}
      </span>
    </span>
  )
}

export function LinkDialog({
  initial,
  initialEmbed = false,
  targets,
  onApply,
  onRemove,
  onClose,
}: {
  initial: string
  initialEmbed?: boolean
  targets: readonly LinkTarget[]
  onApply: (href: string, label?: string, embed?: boolean) => void
  onRemove: () => void
  onClose: () => void
}) {
  const [value, setValue] = useState(initial)
  const [embed, setEmbed] = useState(initialEmbed)
  const [embedsOn] = useState(() => artifactEmbedsOn())
  const [error, setError] = useState<string | undefined>()
  const typed = normalizeLink(value)
  const provider = embedsOn && typed !== null ? parseEmbedUrl(typed)?.provider : undefined
  const embedFor = (href: string) => (embedsOn ? embed && parseEmbedUrl(href) !== null : undefined)
  const apply = () => {
    const href = normalizeLink(value)
    if (!href) {
      setError('Enter a web address that starts with http, https, mailto or tel.')
      return
    }
    onApply(href, undefined, embedFor(href))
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
        {embedsOn && typed && !provider && (
          <FormGroup.Help>
            Shows as a link. Cards work for Loom, YouTube, Vimeo, Figma, Google Docs and Sheets.
          </FormGroup.Help>
        )}
      </FormGroup>
      {provider && typed && (
        <FormGroup>
          <Label id="editor-link-embed">Show it as</Label>
          <RadioGroup<'embed' | 'link'>
            variant="radio-block"
            aria-labelledby="editor-link-embed"
            value={embed ? 'embed' : 'link'}
            onValueChange={(next) => setEmbed(next === 'embed')}
          >
            <RadioGroup.Item
              value="embed"
              description={
                <>
                  {PLAYABLE.has(provider)
                    ? 'Readers play it from the page.'
                    : 'Readers open it from the page.'}
                  <CardPreview provider={provider} />
                </>
              }
            >
              Card
            </RadioGroup.Item>
            <RadioGroup.Item
              value="link"
              description={
                <>
                  Plain text link in the sentence.
                  <LinkPreview href={typed} />
                </>
              }
            >
              Link
            </RadioGroup.Item>
          </RadioGroup>
          <FormGroup.Help>
            Cards work for Loom, YouTube, Vimeo, Figma, Google Docs and Sheets.
          </FormGroup.Help>
        </FormGroup>
      )}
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
            onClick={() =>
              onApply(pageHref(target.id), target.title, embedFor(pageHref(target.id)))
            }
          />
        ))}
      </div>
    </DialogShell>
  )
}

export function ImageDialog({
  media,
  onAdd,
  onClose,
}: {
  media: boolean
  onAdd: (file: File, alt: string) => void
  onClose: () => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [alt, setAlt] = useState('')
  const [error, setError] = useState<string | undefined>()
  const insert = () => {
    if (!file) {
      setError(media ? 'Choose an image, video or audio file first.' : 'Choose an image first.')
      return
    }
    onAdd(file, alt.trim())
  }
  return (
    <DialogShell
      open
      title={media ? 'Add an image, video or audio' : 'Add an image'}
      body={
        media
          ? 'The file is uploaded and kept with the artifact. Images are shown in the text; video and audio play in the published page. MP4 and WebM video, MP3 and OGG audio.'
          : 'The image is uploaded and kept with the artifact. In a document that is not saved yet it is stored inside the text and large images are shrunk.'
      }
      onDismiss={onClose}
      error={error}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" variant="primary" onClick={insert}>
            {media ? 'Add file' : 'Add image'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="editor-image-file">{media ? 'File' : 'Image'}</Label>
        <FileUpload
          accept={Object.fromEntries(
            (media ? MEDIA_ACCEPT_TYPES : IMAGE_TYPES).map((type) => [type, []]),
          )}
          multiple={false}
          maxFiles={1}
          onFilesChange={(files) => {
            setFile(files[0] ?? null)
            setError(undefined)
          }}
          onFilesRejected={() => {
            setFile(null)
            setError(
              media
                ? 'Only PNG, JPEG, GIF and WebP images, MP4 and WebM video, and MP3 and OGG audio can be added.'
                : 'Only PNG, JPEG, GIF and WebP images can be added.',
            )
          }}
        >
          <FileUpload.DropZone
            inputId="editor-image-file"
            aria-label={media ? 'File to add' : 'Image to add'}
          >
            <Upload aria-hidden className="tw:size-8 tw:text-muted-foreground" />
            <p className="tw:m-0 tw:text-sm">
              <strong>{media ? 'Drop a file here' : 'Drop an image here'}</strong> or click to
              choose
            </p>
          </FileUpload.DropZone>
          <FileUpload.FileList files={file ? [file] : []} onRemove={() => setFile(null)} />
        </FileUpload>
      </FormGroup>
      {(!file || file.type.startsWith('image/')) && (
        <FormGroup>
          <Label htmlFor="editor-image-alt">Description for people who cannot see it</Label>
          <FormGroup.TextInput
            id="editor-image-alt"
            value={alt}
            autoComplete="off"
            onValueChange={setAlt}
          />
        </FormGroup>
      )}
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
