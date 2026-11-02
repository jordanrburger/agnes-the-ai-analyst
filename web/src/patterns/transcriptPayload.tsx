import { ButtonInline, copyToClipboard } from '@keboola/design'
import { useMemo, useState } from 'react'
import { CodeBlock } from './CodeBlock'
import { JsonTree } from './jsonTree'
import { ResultTable } from './ResultTable'
import { toast } from './toast'
import { classifyPayload, csvCaption, prettyPayload } from './transcript'

export interface TranscriptPayloadProps {
  label: string
  raw: string
}

type PayloadMode = 'tree' | 'table' | 'pretty' | 'raw'

const MODE_LABEL: Record<PayloadMode, string> = {
  tree: 'Tree',
  table: 'Table',
  pretty: 'Pretty',
  raw: 'Raw',
}

export function TranscriptPayload({ label, raw }: TranscriptPayloadProps) {
  const shape = useMemo(() => classifyPayload(raw), [raw])
  const pretty = useMemo(() => prettyPayload(raw), [raw])
  const modes = useMemo(
    () =>
      [
        shape.type === 'json' ? 'tree' : null,
        shape.type === 'csv' ? 'table' : null,
        pretty !== raw ? 'pretty' : null,
        'raw',
      ].filter((m): m is PayloadMode => m !== null),
    [shape, pretty, raw],
  )
  const [chosen, setChosen] = useState<PayloadMode | null>(null)
  const mode = chosen !== null && modes.includes(chosen) ? chosen : (modes[0] ?? 'raw')
  const copy = () =>
    copyToClipboard(raw).then(
      () => toast.success('Copied'),
      () => toast.error('Your browser blocked the clipboard. Select the text and copy it.'),
    )
  return (
    <div>
      {mode === 'tree' && shape.type === 'json' ? (
        <div className="transcript__tree" role="group" aria-label={label}>
          <JsonTree value={shape.value} label={label} />
        </div>
      ) : mode === 'table' && shape.type === 'csv' ? (
        <ResultTable
          label={label}
          columns={shape.header}
          rows={shape.rows}
          caption={csvCaption(shape)}
        />
      ) : (
        <CodeBlock label={label} code={mode === 'pretty' ? pretty : raw} />
      )}
      <span className="transcript__control-links">
        {modes.length > 1 &&
          modes
            .filter((m) => m !== mode)
            .map((m) => (
              <ButtonInline key={m} color="link" onClick={() => setChosen(m)}>
                {MODE_LABEL[m]}
              </ButtonInline>
            ))}
        <ButtonInline color="link" onClick={() => void copy()}>
          Copy
        </ButtonInline>
      </span>
    </div>
  )
}
