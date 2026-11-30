import { Button } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { ChevronDown } from '@keboola/design/icons'
import { KindGlyph } from '../../patterns'
import { TYPES, TYPE_ORDER, isBuilderType, type BuilderType } from './types'

const GLYPH = { skill: 'skill', plugin: 'plugins', agent: 'agent_template' } as const

export function TypeMenu({
  type,
  onChoose,
}: {
  type: BuilderType
  onChoose: (type: BuilderType) => void
}) {
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          variant="invisible"
          size="small"
          title="Change what you are building"
          aria-label={`Building a ${TYPES[type].label} — change what you are building`}
        >
          <KindGlyph kind={GLYPH[type]} size={16} />
          {TYPES[type].label}
          <ChevronDown aria-hidden size={14} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start" className="tw:w-80">
        <DropdownMenu.Label>Build something else</DropdownMenu.Label>
        <DropdownMenu.RadioGroup
          value={type}
          onValueChange={(next: string) => isBuilderType(next) && next !== type && onChoose(next)}
        >
          {TYPE_ORDER.map((key) => (
            <DropdownMenu.RadioItem
              key={key}
              value={key}
              indicator="check"
              closeOnSelect
              icon={<KindGlyph kind={GLYPH[key]} size={16} />}
            >
              <span className="tw:flex tw:flex-col tw:gap-0.5 tw:py-0.5">
                <span>{TYPES[key].label}</span>
                <span className="tw:text-xs tw:whitespace-normal tw:text-muted-foreground">
                  {TYPES[key].what}
                </span>
              </span>
            </DropdownMenu.RadioItem>
          ))}
        </DropdownMenu.RadioGroup>
        <DropdownMenu.Separator />
        <DropdownMenu.Label>
          Your {TYPES[type].label.toLowerCase()} draft is kept — switch back any time.
        </DropdownMenu.Label>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
