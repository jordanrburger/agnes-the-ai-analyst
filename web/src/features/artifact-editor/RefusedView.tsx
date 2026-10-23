import { Button } from '@keboola/design'
import { DownloadIcon } from '@keboola/design/icons'
import { StateView } from '../../patterns'
import type { WorkingCopy } from './api'
import { downloadMarkdown } from './download'

export function RefusedView({ copy, reason }: { copy: WorkingCopy; reason: string }) {
  const ask = copy.artifact_id
    ? `/chat?q=${encodeURIComponent(
        `I want to edit the artifact "${copy.title}" (${window.location.origin}/artifacts/${encodeURIComponent(copy.artifact_id)}). Read its current version first, then ask me what to change.`,
      )}`
    : null
  return (
    <div style={{ maxWidth: 640, margin: '48px auto', padding: '0 16px' }}>
      <StateView
        state="blocked"
        message={`${reason} Edit it with Agnes instead, so nothing in it is lost.`}
        action={
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {ask && (
              <Button type="button" variant="primary" onClick={() => window.location.assign(ask)}>
                Edit with Agnes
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
