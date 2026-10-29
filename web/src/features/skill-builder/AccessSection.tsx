import { Button, FormGroup, Label, RadioGroup } from '@keboola/design'
import { Note, ResourceChip } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import { accessSummary, type AccessTier } from './model'
import { TYPES } from './types'
import type { SkillBuilder } from './useSkillBuilder'

const isTier = (value: string): value is AccessTier =>
  value === 'private' || value === 'groups' || value === 'everyone'

export function AccessSection({
  builder,
  destination,
}: {
  builder: SkillBuilder
  destination: string
}) {
  const { type, draft, editing, accessTier, open, setOpen, setAccess } = builder
  const { removeGroup, setPickerOpen } = builder
  if (!type) return null
  const noun = TYPES[type].label.toLowerCase()
  const groups = draft.share_groups.map((group) => (
    <span key={group.id} className="tw:inline-flex tw:items-center tw:gap-1">
      <ResourceChip kind="group" name={group.name || group.id} />
      {!editing && (
        <Button
          variant="invisible"
          size="small"
          aria-label={`Remove ${group.name || group.id}`}
          onClick={() => removeGroup(group.id)}
        >
          ✕
        </Button>
      )}
    </span>
  ))
  return (
    <BuilderSection
      number={3}
      title="Access"
      name="access"
      summary={accessSummary(draft)}
      open={open.access}
      onOpenChange={(access) => setOpen((now) => ({ ...now, access }))}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {editing
          ? `Who can use this ${noun}. Changed from the Library, not here.`
          : `Who can use this ${noun} once it is saved.`}
      </p>
      {editing ? (
        <>
          <p className="tw:m-0">{accessSummary(draft)}</p>
          {groups.length > 0 && <div className="tw:flex tw:flex-wrap tw:gap-2">{groups}</div>}
          <Note tone="neutral">
            Sharing is changed from this item’s page in the Library, where it applies to what is
            already published rather than to a draft.
          </Note>
        </>
      ) : (
        <>
          <FormGroup>
            <Label id="skb-access">Who can use this</Label>
            <RadioGroup<string>
              variant="radio-block"
              orientation="vertical"
              aria-labelledby="skb-access"
              value={accessTier}
              onValueChange={(value: string) => isTier(value) && setAccess(value)}
            >
              <RadioGroup.Item
                value="private"
                description={`It lands in your ${destination} and nobody else sees it.`}
              >
                Only me
              </RadioGroup.Item>
              <RadioGroup.Item
                value="groups"
                description="Shared with the groups you pick — they can find it, open it and add it. Nobody else can."
              >
                These groups
              </RadioGroup.Item>
              <RadioGroup.Item
                value="everyone"
                description="Published to the Library after the automated review, then available to everyone here."
              >
                Everyone in the organization
              </RadioGroup.Item>
            </RadioGroup>
          </FormGroup>
          {accessTier === 'groups' && (
            <>
              {groups.length > 0 ? (
                <div className="tw:flex tw:flex-wrap tw:gap-2">{groups}</div>
              ) : (
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                  No groups yet — nobody but you can see it until you add one.
                </p>
              )}
              <div>
                <Button variant="secondary" onClick={() => setPickerOpen('groups')}>
                  + Choose groups
                </Button>
              </div>
            </>
          )}
        </>
      )}
    </BuilderSection>
  )
}
