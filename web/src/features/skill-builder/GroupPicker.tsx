import { useQuery } from '@tanstack/react-query'
import { ResourcePicker } from '../../patterns'
import type { SkillBuilder } from './useSkillBuilder'
import { pluralize } from '../../patterns/pluralize'

export function GroupPicker({ builder }: { builder: SkillBuilder }) {
  const { client, draft, pickerOpen, setPickerOpen, addGroups } = builder
  const open = pickerOpen === 'groups'
  const targets = useQuery({
    queryKey: ['sharing-groups'],
    queryFn: client.shareTargets,
    enabled: open,
  })
  const groups = (targets.data ?? []).filter((target) => !target.is_everyone)
  const picked = new Set(draft.share_groups.map((group) => group.id))
  return (
    <ResourcePicker
      open={open}
      title="Share with"
      source="skill-builder-groups"
      noun={{ one: 'group', other: 'groups' }}
      kinds={[
        {
          key: 'group',
          label: 'Groups',
          glyph: 'group',
          items: groups.map((group) => ({ id: group.id, kind: 'group', name: group.name })),
        },
      ]}
      unavailable={(item) => (picked.has(item.id) ? 'Already added' : null)}
      held={(item) => picked.has(item.id)}
      empty={
        targets.isError
          ? 'Could not load your groups.'
          : targets.isPending
            ? 'Reading your groups…'
            : 'You are not in any group yet, so there is nobody to share with. An admin adds people to groups.'
      }
      footer={
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Groups you are in. Anyone in one of them can find this, open it and add it — nobody else
          can. Need a group that is not here? Only an admin can create one or add you to it.
        </p>
      }
      submitLabel={(count) => `Add ${pluralize(count, 'group')}`}
      onSubmit={(chosen) => addGroups(chosen.map((item) => ({ id: item.id, name: item.name })))}
      onDismiss={() => setPickerOpen(null)}
    />
  )
}
