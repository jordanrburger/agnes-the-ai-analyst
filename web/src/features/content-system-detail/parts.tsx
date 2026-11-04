import { Badge, Switch } from '@keboola/design'
import { useMemo, useState } from 'react'
import { AppLink, CodeBlock, Note } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { guideMarkdown } from './guide'
import { exampleSource, sectionMarks, type ContentSystemPage } from './model'

export function GuideMeta({ page }: { page: ContentSystemPage }) {
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
      <Badge color={page.builtin ? 'green-inverse' : 'blue-inverse'}>
        {page.builtin ? 'Built in' : 'Store'}
      </Badge>
      <span className="tw:font-mono">{page.ref}</span>
      <span>
        · {page.publisher} · {page.provenance}
      </span>
    </span>
  )
}

export function Guide({ page }: { page: ContentSystemPage }) {
  const source = useMemo(() => guideMarkdown(page), [page])
  return <ProseBlock source={source} />
}

export function Showcase({ page }: { page: ContentSystemPage }) {
  if (!page.showcase) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <Note tone="neutral">
        {page.showcase_url ? (
          <>
            This is one article written in this style.{' '}
            <AppLink href={page.showcase_url}>Open the showcase artifact on this style</AppLink> to
            compare every style side by side.
          </>
        ) : (
          'This is one article written in this style. The full switcher showcase, with every style side by side, becomes available as an artifact after an administrator imports the worked examples.'
        )}
      </Note>
      <ProseBlock source={page.showcase} />
      <CodeBlock label="Markdown" code={page.showcase} wrap />
    </div>
  )
}

export function WorkedExample({ page }: { page: ContentSystemPage }) {
  const [structure, setStructure] = useState(true)
  const marks = useMemo(() => sectionMarks(page.payload), [page.payload])
  const example = page.example ?? ''
  const source = useMemo(
    () => exampleSource(example, marks, structure),
    [example, marks, structure],
  )
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <Note tone="neutral">
        A worked example: a fictional company written in this content system.
        {page.example_url && (
          <>
            {' '}
            <AppLink href={page.example_url}>Open the example artifact</AppLink>.
          </>
        )}
      </Note>
      <span className="tw:inline-flex tw:items-center tw:gap-2">
        <Switch aria-label="Show structure" checked={structure} onCheckedChange={setStructure} />
        Show structure
      </span>
      <ProseBlock source={source} />
      <CodeBlock label="Markdown" code={example} wrap />
    </div>
  )
}
