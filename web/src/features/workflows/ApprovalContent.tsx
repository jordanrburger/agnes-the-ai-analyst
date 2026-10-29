import { ButtonInline } from '@keboola/design'
import { useState } from 'react'
import { CodeBlock, FactList, Note, type Fact } from '../../patterns'
import {
  envelopeInput,
  escapeHidden,
  hasHiddenChars,
  isPlainLine,
  PREVIEW_CHARS,
  prettyJson,
  previewOf,
} from './approvalContent'
import { humanize, isObj, originText } from './present'
import type { FieldOrigin } from './types'

function Text({ text, label }: { text: string; label: string }) {
  const [all, setAll] = useState(false)
  const partial = !all && text.length > PREVIEW_CHARS
  const total = text.length.toLocaleString('en-US')
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <CodeBlock code={partial ? previewOf(text) : text} label={label} wrap />
      {text.length > PREVIEW_CHARS && (
        <div className="tw:flex tw:items-center tw:gap-2">
          {partial && (
            <span>
              Partial preview: {previewOf(text).length.toLocaleString('en-US')} of {total}{' '}
              characters.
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

function StringValue({ name, text }: { name: string; text: string }) {
  const hidden = hasHiddenChars(text)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {hidden && (
        <Note tone="warn" heading="Contains invisible characters">
          This text has characters that do not show on screen, such as zero-width or text-direction
          marks. They are written out below as \uXXXX codes.
        </Note>
      )}
      {isPlainLine(text) && !hidden ? (
        <span>{text}</span>
      ) : (
        <Text text={text} label={humanize(name)} />
      )}
      {hidden && <Text text={escapeHidden(text)} label={`${humanize(name)} with codes`} />}
    </div>
  )
}

function ValueView({ name, value }: { name: string; value: unknown }) {
  if (typeof value === 'string') return <StringValue name={name} text={value} />
  if (value === null || typeof value === 'number' || typeof value === 'boolean') {
    return <span>{String(value)}</span>
  }
  return <Text text={prettyJson(value)} label={humanize(name)} />
}

export function ValueRows({
  entries,
  label,
}: {
  entries: readonly [string, unknown][]
  label: string
}) {
  if (entries.length === 0) return <span>Nothing</span>
  const facts: Fact[] = entries.map(([name, value]) => ({
    label: humanize(name),
    title: name,
    key: name,
    value: <ValueView name={name} value={value} />,
  }))
  return <FactList facts={facts} layout="properties" label={label} />
}

export function DestinationView({ destination }: { destination: unknown }) {
  if (isObj(destination)) {
    return <ValueRows entries={Object.entries(destination)} label="Where it goes" />
  }
  return <Text text={prettyJson(destination)} label="Where it goes" />
}

export function SentView({ content }: { content: Record<string, unknown> }) {
  const [json, setJson] = useState(false)
  const entries = envelopeInput(content.payload)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {entries ? (
        <ValueRows entries={entries} label="Exactly what is sent" />
      ) : (
        <Text text={prettyJson(content.payload)} label="Exactly what is sent" />
      )}
      {entries && (
        <>
          <ButtonInline color="muted" aria-expanded={json} onClick={() => setJson(!json)}>
            {json ? 'Hide full action (JSON)' : 'Show full action (JSON)'}
          </ButtonInline>
          {json && <Text text={prettyJson(content)} label="Full action (JSON)" />}
        </>
      )}
    </div>
  )
}

export function approvalOriginFacts(entries: readonly FieldOrigin[]): Fact[] {
  return entries.map((entry) => {
    if (entry.sent === false) {
      return {
        label: entry.field ? humanize(entry.field) : 'More',
        value: 'Not sent: it was left empty',
      }
    }
    const tail = entry.truncated ? '; and more' : ''
    const plain = [...new Set(entry.sources.map((source) => originText(source, true)))].join('; ')
    const full = entry.sources.map((source) => originText(source)).join('; ')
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
