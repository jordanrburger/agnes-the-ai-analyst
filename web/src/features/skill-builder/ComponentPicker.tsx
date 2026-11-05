import { useQuery } from '@tanstack/react-query'
import { ResourcePicker, type PickerItem } from '../../patterns'
import { MAX_COMPONENTS } from './model'
import type { SkillBuilder } from './useSkillBuilder'
import { pluralize } from '../../patterns/pluralize'

export function ComponentPicker({ builder }: { builder: SkillBuilder }) {
  const { client, draft, pickerOpen, setPickerOpen, addComponents } = builder
  const open = pickerOpen === 'components'
  const pool = useQuery({ queryKey: ['skill-builder-pool'], queryFn: client.pool, enabled: open })
  const picked = new Set(draft.components.map((component) => component.id))
  const items = (kind: string): PickerItem[] =>
    (pool.data ?? [])
      .filter((entity) => (kind === 'agent' ? entity.type === 'agent' : entity.type !== 'agent'))
      .map((entity) => ({
        id: entity.id,
        kind,
        name: entity.title || entity.name,
        meta: entity.description ?? undefined,
        keywords: `${entity.name} ${entity.category ?? ''}`,
      }))
  return (
    <ResourcePicker
      open={open}
      title="Add to this plugin"
      source="skill-builder-components"
      kinds={[
        { key: 'skill', label: 'Skills', glyph: 'skill', items: items('skill') },
        { key: 'agent', label: 'Agent templates', glyph: 'agent_template', items: items('agent') },
      ]}
      unavailable={(item) =>
        picked.has(item.id)
          ? 'Already in this plugin'
          : picked.size >= MAX_COMPONENTS
            ? `A plugin can hold at most ${MAX_COMPONENTS} items.`
            : null
      }
      held={(item) => picked.has(item.id)}
      empty={
        pool.isError
          ? 'Could not load the Library right now — try reloading the page.'
          : pool.isPending
            ? 'Reading the Library…'
            : 'No skills or agent templates in the Library yet — author one first, then come back to bundle it.'
      }
      footer={
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Skills and agent templates already in the Library. Adding one copies it into your bundle
          and leaves the original where it is. Nothing that fits? Author it as a skill first — it
          publishes on its own, and you can bundle it afterwards.
        </p>
      }
      submitLabel={(count) => `Add ${pluralize(count, 'item')}`}
      onSubmit={(chosen) => {
        const ids = new Set(chosen.map((item) => item.id))
        addComponents((pool.data ?? []).filter((entity) => ids.has(entity.id)))
      }}
      onDismiss={() => setPickerOpen(null)}
    />
  )
}
