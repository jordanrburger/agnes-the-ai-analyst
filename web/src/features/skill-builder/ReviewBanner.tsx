import { Note, type NoteAction } from '../../patterns'
import type { Home } from './types'
import { libraryHref } from './useSaveFlow'
import type { SkillBuilder } from './useSkillBuilder'

export function ReviewBanner({ builder, home }: { builder: SkillBuilder; home: Home }) {
  const { banner, revise } = builder.flow
  if (!banner) return null
  const href = libraryHref(banner.entityId)
  const actions: NoteAction[] =
    banner.kind === 'ok'
      ? [{ label: `Open in ${home.label} →`, href }]
      : banner.kind === 'err'
        ? [
            { label: 'Back to editing', onClick: revise },
            { label: `See it in ${home.label}`, href },
          ]
        : []
  return (
    <Note
      role="status"
      tone={banner.kind === 'err' ? 'danger' : 'neutral'}
      heading={banner.title}
      actions={actions.length ? actions : undefined}
    >
      {banner.hint}
    </Note>
  )
}
