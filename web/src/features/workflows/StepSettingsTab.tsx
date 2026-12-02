import { Button, ButtonInline } from '@keboola/design'
import { useEffect, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { FactList, SidePanelSection, StateView } from '../../patterns'
import type { StepEdit } from './editor/DiagramEditor'
import { fieldOriginFacts, ORIGINS_LABEL, type StepDetail } from './present'
import { stepFacts } from './StepFacts'
import type { FieldOrigin } from './types'

export function CardSave({
  dirty,
  saving,
  blocked,
  activator,
  runVersion,
  onSave,
  onCancel,
}: {
  dirty: boolean
  saving: boolean
  blocked: string | null
  activator: string
  runVersion: number | null
  onSave: () => void
  onCancel: () => void
}) {
  const footer = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (dirty) footer.current?.scrollIntoView?.({ block: 'nearest' })
  }, [dirty])
  if (!dirty) return null
  return (
    <div
      ref={footer}
      data-avoid-pill
      data-card-footer
      className="tw:sticky tw:bottom-0 tw:z-10 tw:flex tw:flex-col tw:gap-2 tw:border-t tw:border-border tw:bg-card tw:pt-3"
    >
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
        {`${runVersion !== null ? `This run keeps version ${runVersion}. ` : ''}Saving adds a new version; runs use it once ${activator} ${activator === 'you' ? 'activate' : 'activates'} it.`}
      </p>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-end tw:gap-2">
        <Button type="button" variant="invisible" size="small" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="button" size="small" disabledReason={blocked ?? undefined} onClick={onSave}>
          {saving ? 'Saving…' : 'Save as a new version'}
        </Button>
      </div>
      <p
        className="tw:m-0 tw:text-xs tw:text-muted-foreground"
        style={{ minHeight: 16 }}
        aria-live="polite"
      >
        {blocked !== null && !saving ? blocked : null}
      </p>
    </div>
  )
}

function EditFooter({
  edit,
  stepKey,
  runVersion,
}: {
  edit: StepEdit
  stepKey: string
  runVersion: number | null
}) {
  if (!edit.dirty)
    return edit.savedVersion !== null && edit.savedStep === stepKey ? (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {`Saved as version ${edit.savedVersion}.${runVersion !== null ? ` This run keeps version ${runVersion}.` : ''}`}
      </p>
    ) : null
  return (
    <CardSave
      dirty
      saving={edit.saving}
      blocked={edit.blocked}
      activator={edit.activator}
      runVersion={runVersion}
      onSave={edit.save}
      onCancel={() => edit.cancel(stepKey)}
    />
  )
}

export function StepSettingsTab({
  api,
  stepKey,
  does,
  origins,
  edit,
  reason,
  runVersion,
  onChange,
}: {
  api: ApiClient
  stepKey?: string
  does: { text: string; details: StepDetail[] } | undefined
  origins: readonly FieldOrigin[]
  edit?: StepEdit
  reason?: string | null
  runVersion?: number | null
  onChange?: () => void
}) {
  const present = edit !== undefined && stepKey !== undefined && edit.ready && edit.has(stepKey)
  const watch = edit?.watch
  useEffect(() => {
    if (!present || !watch || stepKey === undefined) return
    watch(stepKey)
    return () => watch(null)
  }, [present, watch, stepKey])
  if (edit && stepKey !== undefined && !edit.ready)
    return <StateView state="loading" message="Preparing the step for editing…" />
  if (present && edit && stepKey !== undefined)
    return (
      <div className="tw:flex tw:flex-col tw:gap-3">
        {runVersion != null && runVersion !== edit.newest && (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {`Shows the values of version ${edit.newest}, the newest. This run used version ${runVersion}.`}
          </p>
        )}
        {edit.fields(stepKey)}
        <EditFooter edit={edit} stepKey={stepKey} runVersion={runVersion ?? null} />
        {onChange && (
          <div>
            <ButtonInline type="button" onClick={onChange}>
              Open in the full editor
            </ButtonInline>
          </div>
        )}
      </div>
    )
  const line =
    edit && stepKey !== undefined
      ? `This step is not in version ${edit.newest}, the newest, so it cannot be changed here.`
      : reason
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList layout="properties" label="What this step does" facts={stepFacts(does, api)} />
      {origins.length > 0 && (
        <SidePanelSection title={ORIGINS_LABEL}>
          <FactList layout="properties" label={ORIGINS_LABEL} facts={fieldOriginFacts(origins)} />
        </SidePanelSection>
      )}
      {line && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{line}</p>}
      {!edit && onChange && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          {runVersion != null && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              {`This run used version ${runVersion}. Changing the step changes the design, not this run.`}
            </p>
          )}
          <div>
            <ButtonInline type="button" onClick={onChange}>
              Open in the full editor
            </ButtonInline>
          </div>
        </div>
      )}
    </div>
  )
}
