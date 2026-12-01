import { Button } from '@keboola/design'
import { DownloadIcon } from '@keboola/design/icons'
import { useRouteContext } from '@tanstack/react-router'
import { StateView } from '../../patterns'
import type { WorkingCopy } from './api'
import { downloadMarkdown } from './download'
import { brandNames } from '../../brand'

const MAX_PROMPT_TITLE = 120

export function editChatPath(
  template: string,
  title: string,
  artifactId: string,
  pageId?: string | null,
): string {
  const cleaned = Array.from(
    title
      .replace(/\s+/g, ' ')
      .replace(/["\u201c\u201d\u201e]/g, '')
      .trim(),
  )
    .slice(0, MAX_PROMPT_TITLE)
    .join('')
  const base = `${window.location.origin}/artifacts/${encodeURIComponent(artifactId)}`
  const url = pageId ? `${base}?page=${encodeURIComponent(pageId)}` : base
  const prompt = template.replace(/\{(title|url)\}/g, (_, key: string) =>
    key === 'title' ? cleaned : url,
  )
  return `/chat?q=${encodeURIComponent(prompt)}`
}

export function RefusedView({ copy, reason }: { copy: WorkingCopy; reason: string }) {
  const { bootstrap } = useRouteContext({ from: '__root__' })
  const brand = brandNames(bootstrap.instance).short
  const template = bootstrap.artifacts?.edit_prompt
  const ask =
    copy.artifact_id && template
      ? editChatPath(template, copy.title, copy.artifact_id, copy.page_id)
      : null
  return (
    <div style={{ maxWidth: 640, margin: '48px auto', padding: '0 16px' }}>
      <StateView
        state="blocked"
        message={`${reason} Edit it with ${brand} instead, so nothing in it is lost.`}
        action={
          <div className="tw:flex tw:gap-2 tw:flex-wrap">
            {ask && (
              <Button type="button" variant="primary" onClick={() => window.location.assign(ask)}>
                Edit with {brand}
              </Button>
            )}
            <Button
              type="button"
              variant="secondary"
              onClick={() => downloadMarkdown(copy.title, copy.markdown)}
            >
              <DownloadIcon aria-hidden size={16} /> Download as Markdown
            </Button>
          </div>
        }
      />
    </div>
  )
}
