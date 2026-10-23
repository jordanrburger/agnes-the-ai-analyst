import { Button } from '@keboola/design'
import { useRef, useState } from 'react'
import { CodeBlock, ConfirmAction, SidePanel } from '../../patterns'
import type { FormSection, FormSections, FormValues } from '../../patterns/FormPage'
import { StateView } from '../../patterns/StateView'
import { ProseHtml, type ServerSanitizedHtml } from '../../patterns/ProseView'
import type { AdminNewsApi, NewsDraftInput, NewsPreview, NewsVersion } from './api'

const FORMAT_EXAMPLE = `<div class="callout callout-warn"><strong>Heads up:</strong> rolling restart 14:00 UTC.</div>

<div class="video-embed">
  <iframe src="https://www.youtube.com/embed/abc123"></iframe>
</div>

<section class="news-section">
  <h2>Big news</h2>
  <div class="news-grid-2">
    <div>Column 1</div>
    <div>Column 2</div>
  </div>
</section>

<a class="news-cta" href="/setup-advanced">Open advanced setup</a>`

const ALLOWED_TAGS =
  'p, h1–h6, ul, ol, li, strong, em, code, pre, blockquote, a, img, span, div, section, table, thead, tbody, tr, th, td, details, summary, figure, figcaption, iframe'

function FormatHelp() {
  return (
    <details>
      <summary>Format help — what HTML and classes are allowed</summary>
      <p>
        Tags allowed: <code>{ALLOWED_TAGS}</code>. Anything else is stripped.
      </p>
      <p>Use these documented classes for consistent styling:</p>
      <CodeBlock code={FORMAT_EXAMPLE} label="Copy example" />
      <p>
        Iframe <code>src</code> must be on YouTube, Vimeo, or Loom — anything else has the iframe
        stripped on save.
      </p>
    </details>
  )
}

function inputOf(values: FormValues): NewsDraftInput {
  return { intro: String(values.intro ?? ''), content: String(values.content ?? '') }
}

function savedPreview(draft: NewsVersion | null): NewsPreview | null {
  if (!draft) return null
  return {
    intro: draft.intro as ServerSanitizedHtml,
    content: draft.content as ServerSanitizedHtml,
  }
}

export interface DraftPanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  draft: NewsVersion | null
  draftLoaded: boolean
  draftError: string | null
  client: AdminNewsApi
  forms: FormSections
  onSave: (input: NewsDraftInput) => Promise<unknown>
  onPublish: () => void
  lockEscape: boolean
}

export function DraftPanel({
  open,
  onOpenChange,
  draft,
  draftLoaded,
  draftError,
  client,
  forms,
  onSave,
  onPublish,
  lockEscape,
}: DraftPanelProps) {
  const [preview, setPreview] = useState<NewsPreview | null>(null)
  const [discarding, setDiscarding] = useState(false)
  const session = useRef(0)
  const shown = preview ?? savedPreview(draft)

  const close = () => {
    session.current += 1
    setPreview(null)
    setDiscarding(false)
    onOpenChange(false)
  }

  const dirty = forms.dirty

  const section: FormSection = {
    id: 'draft',
    title: draft ? `Draft (v${draft.version})` : 'New draft',
    intro: <FormatHelp />,
    fields: [
      {
        kind: 'multiline',
        name: 'intro',
        label: 'Intro / perex (shown on /home)',
        placeholder: '<p>Short HTML perex shown at the bottom of /home. Keep it tight.</p>',
        minRows: 4,
      },
      {
        kind: 'multiline',
        name: 'content',
        label: 'Full content (shown on /news)',
        placeholder:
          '<h1>Full body</h1>\n<p>Use the documented classes — see Format help below.</p>',
        minRows: 12,
      },
    ],
    values: { intro: draft?.intro ?? '', content: draft?.content ?? '' },
    submitLabel: 'Save draft',
    test: {
      label: 'Preview',
      run: async (values) => {
        const started = session.current
        const rendered = await client.preview(inputOf(values))
        if (started === session.current) setPreview(rendered)
        return { ok: true, message: 'Preview updated below.' }
      },
    },
    onSubmit: async (values) => {
      await onSave(inputOf(values))
      setPreview(null)
    },
  }

  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => {
        if (next) onOpenChange(true)
        else if (dirty) setDiscarding(true)
        else close()
      }}
      title="News draft"
      subtitle="Compose the news intro shown at the bottom of /home."
      size="wide"
      lockEscape={lockEscape || discarding}
      footer={
        <span title={!draft || dirty ? 'Save the draft first' : undefined}>
          <Button variant="primary" disabled={!draft || dirty} onClick={onPublish}>
            Publish this draft
          </Button>
        </span>
      }
    >
      {draftLoaded ? (
        forms.body(section, 'draft')
      ) : draftError ? (
        <StateView state="failed" message={'Could not load the draft: ' + draftError} />
      ) : (
        <StateView state="loading" message="Loading the draft…" />
      )}
      <h3>Preview (sanitized, as of the last Preview or save)</h3>
      {shown && (shown.intro || shown.content) ? (
        <>
          <ProseHtml html={shown.intro} />
          <hr />
          <ProseHtml html={shown.content} />
        </>
      ) : (
        <StateView
          state="empty"
          message="Nothing to preview yet. Write the intro or content, then click Preview."
        />
      )}
      <ConfirmAction
        open={discarding}
        title="Discard unsaved changes?"
        body="The draft has edits you have not saved. Closing the editor discards them."
        confirmLabel="Discard"
        tone="danger"
        busy={false}
        onCancel={() => setDiscarding(false)}
        onConfirm={close}
      />
    </SidePanel>
  )
}
