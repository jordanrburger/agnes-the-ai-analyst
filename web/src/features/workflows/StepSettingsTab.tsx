import { Button } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { FactList, SidePanelSection } from '../../patterns'
import { fieldOriginFacts, ORIGINS_LABEL, type StepDetail } from './present'
import { stepFacts } from './StepFacts'
import type { FieldOrigin } from './types'

export function StepSettingsTab({
  api,
  does,
  origins,
  onChange,
}: {
  api: ApiClient
  does: { text: string; details: StepDetail[] } | undefined
  origins: readonly FieldOrigin[]
  onChange?: () => void
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList layout="properties" label="What this step does" facts={stepFacts(does, api)} />
      {origins.length > 0 && (
        <SidePanelSection title={ORIGINS_LABEL}>
          <FactList layout="properties" label={ORIGINS_LABEL} facts={fieldOriginFacts(origins)} />
        </SidePanelSection>
      )}
      {onChange && (
        <div>
          <Button type="button" variant="secondary" size="small" onClick={onChange}>
            Change this step
          </Button>
        </div>
      )}
    </div>
  )
}
