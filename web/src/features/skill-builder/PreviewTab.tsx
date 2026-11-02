import { Button } from '@keboola/design'
import { useState } from 'react'
import { Note, StateView } from '../../patterns'
import { FramedPage } from '../notifications/FramedPage'
import { PreviewCard } from './PreviewCard'
import { previewSrc, type PreviewSession } from './usePreviewSession'
import type { SkillBuilder } from './useSkillBuilder'

const IGNORE = () => undefined

export function PreviewTab({
  builder,
  session,
  live,
  onRestart,
}: {
  builder: SkillBuilder
  session: PreviewSession
  live: boolean
  onRestart: () => void
}) {
  const { type } = builder
  const [unavailable, setUnavailable] = useState<string | null>(null)
  if (!type || !live) return <PreviewCard builder={builder} />
  const skill = type === 'skill'
  return (
    <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:gap-3">
      <Note
        tone="neutral"
        actions={session.kind === 'ready' ? [{ label: 'Restart', onClick: onRestart }] : undefined}
      >
        {skill
          ? 'A real session with this draft skill loaded, and nothing else changed. It exists here only. Ask for something this skill covers — it is loaded in this session.'
          : 'A real session running this template as its brief. It has no data access of its own — neither will anyone who installs it. Talk to it the way someone who installs it would.'}
      </Note>
      {session.kind === 'locked' ? (
        <StateView
          state="blocked"
          message={
            skill
              ? 'Write the skill on the right, then try invoking it here.'
              : 'Write the role on the right, then talk to it here.'
          }
        />
      ) : session.kind === 'failed' ? (
        <StateView
          state="failed"
          message={session.message}
          action={
            <Button variant="secondary" onClick={onRestart}>
              Try again
            </Button>
          }
        />
      ) : session.kind === 'ready' && unavailable === session.id ? (
        <StateView
          state="failed"
          message="The preview chat could not be opened here."
          action={
            <Button variant="secondary" onClick={onRestart}>
              Try again
            </Button>
          }
        />
      ) : session.kind === 'ready' ? (
        <div className="tw:min-h-0 tw:flex-1">
          <FramedPage
            key={session.id}
            src={previewSrc(session.id, session.agent)}
            title={skill ? 'Skill preview' : 'Agent template preview'}
            onLocation={IGNORE}
            onEscape={IGNORE}
            onUnavailable={() => setUnavailable(session.id)}
          />
        </div>
      ) : (
        <StateView state="loading" message="Preparing the preview…" />
      )}
    </div>
  )
}
