import { Note } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import { SURFACE_DEFS, surfaceSummary } from '../agent-settings/ingredients'
import { IngredientRow, RowText, ToggleButton } from '../agent-settings/IngredientRow'
import type { Surfaces } from '../agent-settings/model'
import { useSectionLink } from '../agent-settings/sectionLink'

export interface SurfacesSectionProps {
  number: number
  surfaces: Surfaces
  readOnly: boolean
  onChange: (surfaces: Surfaces) => void
}

export function SurfacesSection({ number, surfaces, readOnly, onChange }: SurfacesSectionProps) {
  const link = useSectionLink('surfaces')
  return (
    <BuilderSection
      {...link}
      number={number}
      title="Surfaces"
      note="where it runs"
      summary={surfaceSummary(surfaces)}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Web chat today; the rest as each surface lands.
      </p>
      <Note tone="neutral">
        Web chat is where this agent runs today — every card&apos;s Chat opens it. The other
        surfaces are being rolled out one by one; marking one records where you want this agent once
        it lands, and publishes nothing yet.
      </Note>
      {SURFACE_DEFS.map((def) => {
        const on = def.base === true || surfaces[def.id] === true
        return (
          <IngredientRow
            key={def.id}
            name={def.name}
            kind={def.base ? { label: 'base', color: 'cyan-inverse' } : undefined}
            action={
              <ToggleButton
                on={on}
                onLabel={def.base ? '✓ On' : '✓ Planned'}
                offLabel="+ Mark planned"
                name={def.name}
                disabledReason={
                  def.base === true
                    ? 'Every agent has this surface.'
                    : readOnly
                      ? 'You can view this agent but not change it.'
                      : undefined
                }
                onClick={() => onChange({ ...surfaces, [def.id]: !on })}
              />
            }
          >
            <RowText>{def.hint}</RowText>
          </IngredientRow>
        )
      })}
    </BuilderSection>
  )
}
