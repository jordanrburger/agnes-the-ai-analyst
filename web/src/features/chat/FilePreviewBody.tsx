import { CodeBlock } from '../../patterns/CodeBlock'
import { ResultTable } from '../../patterns/ResultTable'
import type { FilePreview } from './api'
import { TABLE_ROW_CAP, splitMarkdownTables } from './markdownTables'

const columnLetters = (count: number) =>
  Array.from({ length: count }, (_, index) => String.fromCharCode(65 + (index % 26)))

export const previewNote = (data: FilePreview): string => {
  if (data.kind === 'slides') {
    return [
      'Slide text only — not the rendered layout.',
      data.truncated ? 'Showing the first slides.' : '',
    ]
      .filter(Boolean)
      .join(' ')
  }
  if (data.kind === 'sheets') {
    const clipped = data.sheets?.some((sheet) => sheet.truncated)
    return [
      'Stored cell values — not the rendered formatting.',
      clipped ? 'Showing the first rows and columns.' : '',
      data.truncated ? 'Showing the first sheets.' : '',
    ]
      .filter(Boolean)
      .join(' ')
  }
  if (data.kind === 'text') {
    return [
      data.source === 'extracted'
        ? 'Extracted text — not the original layout.'
        : 'File contents, as written.',
      data.truncated ? 'Showing the beginning of the file.' : '',
    ]
      .filter(Boolean)
      .join(' ')
  }
  return ''
}

export const FilePreviewBody = ({ data, name }: { data: FilePreview; name: string }) => {
  if (data.kind === 'image' && data.raw_url) {
    return (
      <img
        src={data.raw_url}
        alt={`Preview of ${name}`}
        className="tw:mx-auto tw:max-w-full tw:object-contain"
        style={{ maxHeight: '60vh' }}
      />
    )
  }
  if (data.kind === 'pdf' && data.raw_url) {
    return (
      <iframe
        src={data.raw_url}
        title={`Preview of ${name}`}
        className="tw:w-full tw:rounded-md tw:border tw:border-border"
        style={{ height: '60vh' }}
      />
    )
  }
  if (data.kind === 'slides') {
    return (
      <div className="tw:flex tw:flex-col tw:gap-3">
        {(data.slides ?? []).map((slide) => (
          <article
            key={slide.index}
            className="tw:border tw:border-border tw:p-3"
            style={{ borderRadius: 'var(--ds-radius-card)' }}
          >
            <span className="tw:text-xs tw:text-muted-foreground">Slide {slide.index}</span>
            {slide.title && <h4 className="tw:m-0 tw:text-sm tw:font-semibold">{slide.title}</h4>}
            {slide.lines.length > 0 && (
              <ul className="tw:m-0 tw:pl-5 tw:text-sm">
                {slide.lines.map((line, index) => (
                  <li key={index}>{line}</li>
                ))}
              </ul>
            )}
            {!slide.title && slide.lines.length === 0 && (
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">No text on this slide.</p>
            )}
          </article>
        ))}
      </div>
    )
  }
  if (data.kind === 'sheets') {
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        {(data.sheets ?? []).map((sheet, index) => (
          <section key={`${sheet.name}-${index}`} className="tw:flex tw:flex-col tw:gap-1">
            <span className="tw:text-xs tw:text-muted-foreground">{sheet.name || 'Sheet'}</span>
            <ResultTable
              label={sheet.name || 'Sheet'}
              columns={columnLetters(Math.max(0, ...sheet.rows.map((row) => row.length)))}
              rows={sheet.rows}
              empty="This sheet is empty."
            />
          </section>
        ))}
      </div>
    )
  }
  if (data.kind === 'text') {
    const blocks = splitMarkdownTables(data.text ?? '')
    if (!blocks.some((block) => block.kind === 'table'))
      return <CodeBlock code={data.text ?? ''} label={`Contents of ${name}`} wrap />
    return (
      <div className="tw:flex tw:flex-col tw:gap-3">
        {blocks.map((block, index) =>
          block.kind === 'table' ? (
            <ResultTable
              key={index}
              label={`Table ${index + 1} in ${name}`}
              columns={block.head}
              rows={block.rows}
              caption={block.clipped ? `Showing the first ${TABLE_ROW_CAP} rows.` : undefined}
              empty="This table has no rows."
            />
          ) : block.text.trim() ? (
            <CodeBlock
              key={index}
              code={block.text.replace(/^\n+|\n+$/g, '')}
              label={`Contents of ${name}`}
              wrap
            />
          ) : null,
        )}
      </div>
    )
  }
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      {data.reason || 'No preview is available for this file.'}
    </p>
  )
}
