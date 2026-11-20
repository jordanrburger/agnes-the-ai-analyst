import { DropdownMenu } from '@keboola/design'
import { ChevronDown } from '@keboola/design/icons'
import { ToolbarButton } from '../../patterns'
import { PEOPLE_HIGHLIGHTS, type PeopleHighlight } from './peopleView'

interface Option {
  label: string
  help: string
  adminOnly?: boolean
}

export const NO_HIGHLIGHT = 'Nothing'

export const HIGHLIGHT_OPTIONS: Record<PeopleHighlight, Option> = {
  leads: { label: 'Leads', help: 'Everyone someone reports to.' },
  agents: {
    label: 'Agents',
    help: 'The agents you can see, each under the person who answers for it.',
  },
  groups: {
    label: 'Groups',
    help: 'Colour people by the groups they belong to and see where groups overlap.',
  },
  questions: {
    label: 'Agent questions',
    help: 'People agents asked something in the last 7 days; a stronger tint means more.',
  },
  gaps: {
    label: 'Coverage gaps',
    help: 'Where nobody can step in: an agent with no backup or no active owner, a person whose Responsibilities have no backup, a topic only one person holds.',
  },
  fixing: {
    label: 'Needs fixing',
    help: 'People whose place in the directory needs fixing: no manager, a manager the directory does not list, a loop of managers, or an account that is deactivated or no longer reported.',
    adminOnly: true,
  },
}

const isHighlight = (value: string): value is PeopleHighlight =>
  PEOPLE_HIGHLIGHTS.some((hl) => hl === value)

export function highlightLabel(hl: PeopleHighlight | undefined): string {
  return hl ? HIGHLIGHT_OPTIONS[hl].label : NO_HIGHLIGHT
}

export function PeopleHighlightMenu({
  value,
  isAdmin,
  onChange,
}: {
  value: PeopleHighlight | undefined
  isAdmin: boolean
  onChange: (next: PeopleHighlight | undefined) => void
}) {
  const shown = isAdmin || value !== 'fixing' ? value : undefined
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <ToolbarButton
          active={shown !== undefined}
          aria-label={`Highlight: ${highlightLabel(shown)}`}
        >
          {`Highlight · ${highlightLabel(shown)}`}
          <ChevronDown aria-hidden size={14} />
        </ToolbarButton>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start" className="tw:w-96">
        <DropdownMenu.Label>What to light up</DropdownMenu.Label>
        <DropdownMenu.RadioGroup
          value={shown ?? 'none'}
          onValueChange={(next: string) => {
            if (next === 'none') onChange(undefined)
            else if (isHighlight(next)) onChange(next)
          }}
        >
          <DropdownMenu.RadioItem value="none" indicator="check" closeOnSelect>
            <span className="tw:flex tw:flex-col tw:gap-0.5 tw:py-0.5">
              <span>{NO_HIGHLIGHT}</span>
              <span className="tw:text-xs tw:whitespace-normal tw:text-muted-foreground">
                Show everyone in the view as they are.
              </span>
            </span>
          </DropdownMenu.RadioItem>
          {PEOPLE_HIGHLIGHTS.filter((hl) => isAdmin || !HIGHLIGHT_OPTIONS[hl].adminOnly).map(
            (hl) => (
              <DropdownMenu.RadioItem key={hl} value={hl} indicator="check" closeOnSelect>
                <span className="tw:flex tw:flex-col tw:gap-0.5 tw:py-0.5">
                  <span>{HIGHLIGHT_OPTIONS[hl].label}</span>
                  <span className="tw:text-xs tw:whitespace-normal tw:text-muted-foreground">
                    {HIGHLIGHT_OPTIONS[hl].help}
                  </span>
                </span>
              </DropdownMenu.RadioItem>
            ),
          )}
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
