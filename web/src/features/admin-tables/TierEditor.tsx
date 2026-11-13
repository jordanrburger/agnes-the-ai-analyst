import { Button, Combobox, MultiCombobox } from '@keboola/design'
import { ArrowDown, ArrowUp } from '@keboola/design/icons'
import { Note, SidePanelSection, matchesAllTerms, type EditableChoice } from '../../patterns'
import type { PolicyColumn } from './policyApi'
import { moveTier, newTier, tierProblem, tierRevealOptions, type Tier } from './policyModel'

export interface TierEditorProps {
  column: string
  info: PolicyColumn | undefined
  remote: boolean
  tiers: readonly Tier[]
  groups: readonly string[]
  groupLabels?: Readonly<Record<string, string>>
  groupsLoading: boolean
  groupsFailed: boolean
  lockedReason: string | undefined
  onChange: (tiers: Tier[]) => void
}

export function TierEditor({
  column,
  info,
  remote,
  tiers,
  groups,
  groupLabels,
  groupsLoading,
  groupsFailed,
  lockedReason,
  onChange,
}: TierEditorProps) {
  const disabled = lockedReason !== undefined
  const reveals = tierRevealOptions(info, remote)
  const problem = tierProblem(tiers, reveals)
  const update = (index: number, patch: Partial<Tier>) =>
    onChange(tiers.map((tier, n) => (n === index ? { ...tier, ...patch } : tier)))
  return (
    <SidePanelSection
      title={`Tiers for ${column}`}
      description="The first tier whose groups the caller is in decides what they see, top to bottom. Everyone else gets what the mask's Everyone else column says."
    >
      {groupsFailed ? (
        <Note tone="neutral">
          Couldn't load this instance's groups. Type a group name, or close the panel and open it
          again to pick from the list.
        </Note>
      ) : null}
      <ol className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
        {tiers.map((tier, index) => {
          const name = `tier ${index + 1} of ${column}`
          return (
            <li key={index} className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
              <div className="tw:min-w-48 tw:flex-1">
                <MultiCombobox<string>
                  aria-label={`Groups for ${name}`}
                  placeholder="Add a group"
                  items={groups}
                  value={tier.groups}
                  isLoading={groupsLoading}
                  disabled={disabled}
                  allowCreate
                  canCreate={(query) => {
                    const typed = query.trim().toLowerCase()
                    return !groups.some(
                      (group) =>
                        group.toLowerCase() === typed ||
                        (groupLabels?.[group] ?? '').toLowerCase() === typed,
                    )
                  }}
                  queryToCreateValue={(query) => query.trim()}
                  itemToStringLabel={(group) => groupLabels?.[group] ?? group}
                  onValueChange={(next) => update(index, { groups: next })}
                />
              </div>
              <div className="tw:min-w-40">
                <Combobox<EditableChoice>
                  aria-label={`Reveal for ${name}`}
                  items={reveals}
                  value={reveals.find((option) => option.value === tier.reveal) ?? null}
                  allowClear={false}
                  disabled={disabled}
                  filter={(option, query) => matchesAllTerms(option.label, query)}
                  itemToStringLabel={(option) => option.label}
                  isItemEqualToValue={(a, b) => a.value === b.value}
                  onValueChange={(next) => {
                    if (next) update(index, { reveal: next.value })
                  }}
                />
              </div>
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label={`Move ${name} up`}
                disabledReason={
                  lockedReason ?? (index === 0 ? 'Already the first tier.' : undefined)
                }
                onClick={() => onChange(moveTier(tiers, index, -1))}
              >
                <ArrowUp />
              </Button>
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label={`Move ${name} down`}
                disabledReason={
                  lockedReason ??
                  (index === tiers.length - 1 ? 'Already the last tier.' : undefined)
                }
                onClick={() => onChange(moveTier(tiers, index, 1))}
              >
                <ArrowDown />
              </Button>
              <Button
                type="button"
                variant="danger"
                size="small"
                aria-label={`Remove ${name}`}
                disabledReason={lockedReason}
                onClick={() => onChange(tiers.filter((_, n) => n !== index))}
              >
                Remove
              </Button>
            </li>
          )
        })}
      </ol>
      <div>
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabledReason={lockedReason}
          onClick={() => onChange([...tiers, newTier()])}
        >
          Add tier
        </Button>
      </div>
      {problem ? <Note tone="warn">{problem}</Note> : null}
    </SidePanelSection>
  )
}
