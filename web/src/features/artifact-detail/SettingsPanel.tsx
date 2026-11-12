import { Button } from '@keboola/design'
import { SidePanel, SidePanelSection, type DetailSection } from '../../patterns'

export interface SettingsPanelProps {
  section: string | null
  sections: DetailSection[]
  onChange: (section: string | null) => void
  confirming: boolean
  dirty: boolean
  final: boolean
  busy: boolean
  onChangeStatus: (status: 'draft' | 'final') => void
}

export function SettingsPanel({
  section,
  sections,
  onChange,
  confirming,
  dirty,
  final,
  busy,
  onChangeStatus,
}: SettingsPanelProps) {
  const active = sections.find((item) => item.id === section)
  return (
    <SidePanel
      open={Boolean(active)}
      onOpenChange={(open) => {
        if (!open) onChange(null)
      }}
      title="Artifact settings"
      closeLabel="Close settings"
      lockEscape={confirming}
      tabs={{
        label: 'Settings group',
        value: section ?? 'lifecycle',
        onChange,
        items: sections.map((item) => ({ value: item.id, label: item.title })),
      }}
    >
      {active && (
        <SidePanelSection
          title={active.title}
          end={
            active.id === 'lifecycle' ? (
              <Button
                variant="secondary"
                disabled={busy}
                disabledReason={
                  dirty ? 'Save settings or close and discard changes first.' : undefined
                }
                onClick={() => onChangeStatus(final ? 'draft' : 'final')}
              >
                {busy ? 'Updating status…' : final ? 'Mark as draft' : 'Mark as final'}
              </Button>
            ) : undefined
          }
        >
          {active.body}
        </SidePanelSection>
      )}
    </SidePanel>
  )
}
