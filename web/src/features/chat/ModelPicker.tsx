import { Badge, Button, Command, Popover, Tooltip } from '@keboola/design'
import { Check, ChevronDown } from '@keboola/design/icons'
import { useState } from 'react'
import { ConfirmAction, QUICK_FILTER_THRESHOLD, matchesAllTerms } from '../../patterns'
import {
  AUTOMATIC_HINT,
  AUTOMATIC_LABEL,
  BUSY_REASON,
  KEEP_LABEL,
  LOAD_FAILED_REASON,
  MODEL_FILTER_LABEL,
  NO_MODEL_MATCH,
  PICKER_TITLE,
  SAVING_REASON,
  SWITCH_BODY,
  SWITCH_LABEL,
  lockedTitle,
  modelLabel,
  switchTitle,
} from './modelChoice'
import type { ModelChoice } from './useModelChoice'

const Row = ({
  value,
  label,
  hint,
  current,
  onPick,
}: {
  value: string
  label: string
  hint?: string
  current: boolean
  onPick: () => void
}) => (
  <Command.Item value={value} onSelect={onPick}>
    <span className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
      <span className="tw:truncate" title={label}>
        {label}
      </span>
      {hint && (
        <span className="tw:truncate tw:text-xs tw:text-muted-foreground" title={hint}>
          {hint}
        </span>
      )}
    </span>
    {current && <Check aria-hidden size={16} />}
  </Command.Item>
)

export const ModelPicker = ({ choice, busy }: { choice: ModelChoice; busy: boolean }) => {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  if (!choice.visible) return null
  if (choice.locked !== null)
    return (
      <Tooltip tooltip={lockedTitle(choice.locked)} triggerAsChild={false}>
        <Badge color="gray-inverse">{choice.locked}</Badge>
      </Tooltip>
    )
  const blocked = choice.failed
    ? LOAD_FAILED_REASON
    : busy
      ? BUSY_REASON
      : choice.saving
        ? SAVING_REASON
        : undefined
  const filterable = choice.models.length + 1 > QUICK_FILTER_THRESHOLD
  const shown = choice.models.filter((model) => matchesAllTerms(model, query))
  const automatic = matchesAllTerms(AUTOMATIC_LABEL, query)
  const pick = (model: string | null) => {
    setOpen(false)
    setQuery('')
    choice.pick(model)
  }
  return (
    <>
      <Popover
        open={open}
        onOpenChange={(next) => {
          setOpen(next)
          if (!next) setQuery('')
        }}
      >
        <Popover.Trigger asChild>
          <Button
            variant="invisible"
            size="small"
            aria-haspopup="listbox"
            title={PICKER_TITLE}
            disabled={blocked !== undefined}
            disabledReason={blocked}
          >
            <span className="tw:max-w-40 tw:truncate" title={modelLabel(choice.current)}>
              {modelLabel(choice.current)}
            </span>
            <ChevronDown aria-hidden size={16} />
          </Button>
        </Popover.Trigger>
        <Popover.Content align="end" side="top" collisionPadding={16} className="tw:w-72 tw:p-0">
          <Command loop shouldFilter={false}>
            <Command.Content>
              {filterable && (
                <Command.Input
                  aria-label={MODEL_FILTER_LABEL}
                  placeholder={MODEL_FILTER_LABEL}
                  autoFocus
                  value={query}
                  onValueChange={setQuery}
                />
              )}
              <Command.List aria-label={PICKER_TITLE} className="tw:max-h-64">
                {!automatic && shown.length === 0 && (
                  <p className="tw:m-0 tw:px-3 tw:py-2 tw:text-sm tw:text-muted-foreground">
                    {NO_MODEL_MATCH}
                  </p>
                )}
                {automatic && (
                  <Row
                    value="automatic"
                    label={AUTOMATIC_LABEL}
                    hint={AUTOMATIC_HINT}
                    current={choice.current === null}
                    onPick={() => pick(null)}
                  />
                )}
                {shown.map((model) => (
                  <Row
                    key={model}
                    value={`model:${model}`}
                    label={model}
                    current={choice.current === model}
                    onPick={() => pick(model)}
                  />
                ))}
              </Command.List>
            </Command.Content>
          </Command>
        </Popover.Content>
      </Popover>
      <ConfirmAction
        open={choice.asking !== null}
        title={switchTitle(choice.asking?.model ?? null)}
        body={SWITCH_BODY}
        confirmLabel={SWITCH_LABEL}
        cancelLabel={KEEP_LABEL}
        tone="primary"
        busy={false}
        onCancel={choice.cancel}
        onConfirm={choice.confirm}
      />
    </>
  )
}
