import { AppLink, Note } from '../../patterns'
import { PreviewCard } from './PreviewCard'
import { TYPES } from './types'
import type { SkillBuilder } from './useSkillBuilder'

export function LeadPane({ builder, destination }: { builder: SkillBuilder; destination: string }) {
  const { type } = builder
  if (!type) return null
  const config = TYPES[type]
  const items =
    destination === 'Plugins' ? 'skills you can already use' : 'items already in your Library'
  return (
    <>
      <Note tone="neutral" heading={config.label}>
        {type === 'agent' ? (
          <>
            An Agent Template is a starting point others build their own{' '}
            <AppLink href="/agents">agent</AppLink> from. Behavior only — whoever uses it brings
            their own data, so nothing you write here inherits yours.
          </>
        ) : (
          config.blurb.replace('{items}', items)
        )}{' '}
        <strong>Takes:</strong> {config.takes}
      </Note>
      <PreviewCard builder={builder} />
    </>
  )
}
