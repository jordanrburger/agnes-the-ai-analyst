import { BuilderSection } from '../../patterns/BuilderShell'
import { MarkdownContent } from './MarkdownContent'
import { bodyStats } from './model'
import { PluginContents } from './PluginContents'
import { TYPES } from './types'
import type { SkillBuilder } from './useSkillBuilder'

export function ContentSection({ builder }: { builder: SkillBuilder }) {
  const { type, draft, bundle, open, setOpen } = builder
  if (!type) return null
  const config = TYPES[type]
  return (
    <BuilderSection
      number={2}
      title={config.secTitle}
      note={config.secNote}
      summary={bodyStats({ type, draft, bundle })}
      open={open.content}
      onOpenChange={(content) => setOpen((now) => ({ ...now, content }))}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{config.secSub}</p>
      {config.source === 'bundle' ? (
        <PluginContents builder={builder} />
      ) : (
        <MarkdownContent builder={builder} />
      )}
    </BuilderSection>
  )
}
