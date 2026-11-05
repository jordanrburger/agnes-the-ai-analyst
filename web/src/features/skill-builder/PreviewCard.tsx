import { Card } from '@keboola/design'
import { FactList, KindGlyph } from '../../patterns'
import { accessSummary, bodyStats, invocationName } from './model'
import { TYPES } from './types'
import type { SkillBuilder } from './useSkillBuilder'

const GLYPH = { skill: 'skill', plugin: 'plugins', agent: 'agent_template' } as const

export function PreviewCard({ builder }: { builder: SkillBuilder }) {
  const { type, draft, bundle, owner, ready } = builder
  if (!type) return null
  const config = TYPES[type]
  const contentLabel =
    config.source !== 'bundle'
      ? 'Content'
      : draft.plugin_source === 'library'
        ? 'Contents'
        : 'Bundle'
  return (
    <Card>
      <div className="tw:flex tw:items-center tw:gap-3">
        <KindGlyph kind={GLYPH[type]} size={28} />
        <div className="tw:min-w-0">
          <strong className="tw:block tw:truncate" title={draft.name || `your-${type}`}>
            {draft.name || `your-${type}`}
          </strong>
          <span className="tw:text-sm tw:text-muted-foreground">
            {draft.category || config.label}
          </span>
        </div>
      </div>
      <p className="tw:text-sm">{draft.description || config.descPreview}</p>
      <FactList
        label="How it will read"
        facts={[
          { label: 'Type', value: config.label },
          type === 'agent'
            ? { label: 'Kind', value: 'Library resource' }
            : { label: 'Invoked as', value: invocationName(draft.name, owner) || '—' },
          { label: contentLabel, value: bodyStats({ type, draft, bundle }) },
          ...(config.source !== 'bundle' && draft.source_file
            ? [{ label: 'Source', value: draft.source_file.name }]
            : []),
          { label: 'Visible to', value: accessSummary(draft) },
          { label: 'Status', value: ready ? 'Ready to save' : 'Draft' },
        ]}
      />
    </Card>
  )
}
