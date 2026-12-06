import { ButtonInline } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import {
  CodeBlock,
  FactList,
  Note,
  ReadMore,
  ResultTable,
  Segmented,
  type Fact,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { ProseInline } from '../../patterns/ProseView'
import { splitReadable } from '../../patterns/readableText'
import { recipientTable } from './RecipientsPreview'
import {
  envelopeInput,
  escapeHidden,
  hasHiddenChars,
  hasHiddenDeep,
  isPlainLine,
  originPath,
  PREVIEW_CHARS,
  prettyJson,
  previewOf,
  type ArtifactLead,
  type DestinationName,
} from './approvalModel'
import { humanize, isObj, originText, type StepTitles } from './present'
import type { FieldOrigin } from './types'
import { formatNumber } from '../../patterns/numberFormat'
import { useBrand } from '../../brand'

function Text({
  text,
  label,
  transform,
}: {
  text: string
  label: string
  transform?: (text: string) => string
}) {
  const [all, setAll] = useState(false)
  const partial = !all && text.length > PREVIEW_CHARS
  const total = formatNumber(text.length)
  const shown = partial ? previewOf(text) : text
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <CodeBlock code={transform ? transform(shown) : shown} label={label} wrap />
      {text.length > PREVIEW_CHARS && (
        <div className="tw:flex tw:items-center tw:gap-2">
          {partial && (
            <span className="tw:text-muted-foreground tw:text-xs">
              Partial preview: {formatNumber(previewOf(text).length)} of {total} characters.
            </span>
          )}
          <ButtonInline color="muted" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? 'Show the preview only' : `Expand to read all ${total} characters`}
          </ButtonInline>
        </div>
      )}
    </div>
  )
}

function Flagged({
  hidden,
  codes,
  children,
}: {
  hidden: boolean
  codes: ReactNode
  children: ReactNode
}) {
  if (!hidden) return <>{children}</>
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <Note
        tone="warn"
        heading="Contains invisible characters"
        details={{ summary: 'Show the text with codes', body: codes }}
      >
        This has characters that do not show on screen, such as zero-width or text-direction marks.
        The codes view writes each as a \u code and each backslash as two.
      </Note>
      {children}
    </div>
  )
}

function StringValue({ name, text }: { name: string; text: string }) {
  const hidden = hasHiddenChars(text)
  const label = humanize(name)
  return (
    <Flagged
      hidden={hidden}
      codes={<Text text={text} label={`${label} with codes`} transform={escapeHidden} />}
    >
      {isPlainLine(text) && !hidden ? <span>{text}</span> : <Text text={text} label={label} />}
    </Flagged>
  )
}

const MARKDOWN_LINES = 16

export type MarkdownView = 'preview' | 'exact'

const LINK_OR_IMAGE = /\]\(|\]\[|<https?:|^[ \t]*\[[^\]\n]{1,200}\]:/m
const HTML_TAG = /<\/?[a-z][a-z0-9-]{0,30}[\s/>]/i

export function MarkdownValue({
  name,
  text,
  shown,
}: {
  name: string
  text: string
  shown?: MarkdownView
}) {
  const [picked, setView] = useState<MarkdownView>('preview')
  const view = shown ?? picked
  const label = humanize(name)
  return (
    <Flagged
      hidden={hasHiddenChars(text)}
      codes={<Text text={text} label={`${label} with codes`} transform={escapeHidden} />}
    >
      <div className="tw:flex tw:flex-col tw:gap-2">
        {shown === undefined && (
          <Segmented
            type="single"
            size="small"
            aria-label={`Show ${label} as`}
            value={view}
            onValueChange={(next: string) => next && setView(next as MarkdownView)}
          >
            <Segmented.Item value="preview">Preview</Segmented.Item>
            <Segmented.Item value="exact">Exact text</Segmented.Item>
          </Segmented>
        )}
        {view === 'preview' ? (
          <>
            <ReadMore lines={MARKDOWN_LINES}>
              <ProseInline source={text} fill />
            </ReadMore>
            {LINK_OR_IMAGE.test(text) && (
              <span className="tw:text-sm tw:text-muted-foreground">
                A link shows its text, not where it points, and an image shows its description.
                Exact text shows each target.
              </span>
            )}
            {HTML_TAG.test(text) && (
              <span className="tw:text-sm tw:text-muted-foreground">
                The text holds HTML, which the preview shows as text and the published artifact
                renders. Exact text shows it as sent.
              </span>
            )}
          </>
        ) : (
          <Text text={text} label={label} />
        )}
      </div>
    </Flagged>
  )
}

function JsonValue({ value, label }: { value: unknown; label: string }) {
  const text = prettyJson(value)
  return (
    <Flagged
      hidden={hasHiddenDeep(value)}
      codes={
        <Text
          text={text}
          label={`${label} with codes`}
          transform={(part) => escapeHidden(part, false)}
        />
      }
    >
      <Text text={text} label={label} />
    </Flagged>
  )
}

function ValueView({ name, value }: { name: string; value: unknown }) {
  if (typeof value === 'string') return <StringValue name={name} text={value} />
  if (value === null || typeof value === 'number' || typeof value === 'boolean') {
    return <span>{String(value)}</span>
  }
  return <JsonValue value={value} label={humanize(name)} />
}

function isMarkdownEntry(
  [name, value]: readonly [string, unknown],
  markdownFields: readonly string[],
): boolean {
  return markdownFields.includes(name) && typeof value === 'string' && value.trim() !== ''
}

function NamedValue({ name }: { name: DestinationName }) {
  return <span title={name.id}>{name.title}</span>
}

export function ValueRows({
  entries,
  label,
  markdownFields = [],
  names = {},
}: {
  entries: readonly [string, unknown][]
  label: string
  markdownFields?: readonly string[]
  names?: Record<string, DestinationName>
}) {
  if (entries.length === 0) return <span>Nothing is sent: this action has no fields</span>
  const argumentTexts: [string, string][] = []
  const flat = entries.flatMap(([name, value]): [string, unknown][] => {
    if (name !== 'arguments' || !isObj(value)) return [[name, value]]
    const { rest, texts } = splitReadable(value)
    if (texts.length === 0) return [[name, value]]
    argumentTexts.push(...texts)
    return Object.keys(rest).length > 0 ? [[name, rest]] : []
  })
  const short = flat.filter((entry) => !isMarkdownEntry(entry, markdownFields))
  const long = [...flat.filter((entry) => isMarkdownEntry(entry, markdownFields)), ...argumentTexts]
  const facts: Fact[] = short.map(([name, value]) => {
    const named = names[name]
    return {
      label: humanize(name),
      title: name,
      key: name,
      value:
        named && value === named.id ? (
          <NamedValue name={named} />
        ) : (
          <ValueView name={name} value={value} />
        ),
    }
  })
  if (long.length === 0) return <FactList facts={facts} layout="properties" label={label} />
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {facts.length > 0 && <FactList facts={facts} layout="properties" label={label} />}
      <FactList
        facts={long.map(([name, value]) => ({
          label: humanize(name),
          key: name,
          value: <MarkdownValue name={name} text={String(value)} />,
        }))}
        layout="stacked"
        label={facts.length > 0 ? `${label}: Markdown` : label}
      />
    </div>
  )
}

export function ArtifactLeadLine({ lead }: { lead: ArtifactLead }) {
  return (
    <span>
      Publishes a new version of{' '}
      {lead.title ? (
        <>
          the artifact <strong>{lead.title}</strong>
        </>
      ) : (
        <span title={lead.artifact}>{'an artifact you can’t open'}</span>
      )}
      {lead.note ? `, with the note “${lead.note}”` : ''}.
    </span>
  )
}

export function DestinationView({ destination }: { destination: unknown }) {
  if (isObj(destination)) {
    return <ValueRows entries={Object.entries(destination)} label="Where it goes" />
  }
  return <JsonValue value={destination} label="Where it goes" />
}

interface Recipient {
  key: string
  name?: string | null
  email?: string | null
  phone?: string | null
}

export function recipientList(payload: unknown): { list: Recipient[]; skipped: number } | null {
  if (
    !isObj(payload) ||
    payload.contract !== 'agnes.recipients' ||
    !Array.isArray(payload.recipients)
  )
    return null
  const list = payload.recipients.filter(isObj).map((item) => ({
    key: String(item.key ?? ''),
    name: typeof item.name === 'string' ? item.name : null,
    email: typeof item.email === 'string' ? item.email : null,
    phone: typeof item.phone === 'string' ? item.phone : null,
  }))
  return { list, skipped: typeof payload.skipped === 'number' ? payload.skipped : 0 }
}

export function SentView({
  content,
  label = 'Exactly what is sent',
  markdownFields,
  names,
}: {
  content: Record<string, unknown>
  label?: string
  markdownFields?: readonly string[]
  names?: Record<string, DestinationName>
}) {
  const brand = useBrand()
  const entries = envelopeInput(content.payload)
  if (!entries) return <JsonValue value={content.payload} label={label} />
  const people = recipientList(content.payload)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <ValueRows entries={entries} label={label} markdownFields={markdownFields} names={names} />
      {people ? (
        <ResultTable
          label="Who will be contacted"
          {...recipientTable(people.list)}
          caption={`${pluralize(people.list.length, 'person', 'people')} on the list${
            people.skipped > 0 ? `; ${pluralize(people.skipped, 'row')} left out` : ''
          }. Approving lets the run contact exactly these people.`}
          empty="Nobody: the query found no one to contact."
        />
      ) : null}
      <Note
        tone="neutral"
        details={{
          summary: 'Show full action (JSON)',
          body: <JsonValue value={content} label="Full action (JSON)" />,
        }}
      >
        The action exactly as {brand.full} stored it.
      </Note>
    </div>
  )
}

export function approvalOriginFacts(entries: readonly FieldOrigin[], titles?: StepTitles): Fact[] {
  return entries.map((entry) => {
    if (entry.sent === false) {
      return {
        label: entry.field ? humanize(entry.field) : 'More',
        value: 'Not sent: it was left empty',
      }
    }
    const tail = entry.truncated ? '; and more' : ''
    const plain = [
      ...new Set(entry.sources.map((source) => originText(source, true, titles))),
    ].join('; ')
    const full = entry.sources
      .map((source) => {
        const path = originPath(source)
        return path
          ? `${originText(source, true, titles)} (${path})`
          : originText(source, true, titles)
      })
      .join('; ')
    return {
      label: entry.field ? humanize(entry.field) : 'More',
      value:
        full === plain ? (
          `${plain}${tail}`
        ) : (
          <>
            <span title={full}>{`${plain}${tail}`}</span>
            <span className="tw:sr-only">{` Full path: ${full}${tail}`}</span>
          </>
        ),
    }
  })
}
