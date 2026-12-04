import { Badge, Button, Command, Popover, Tooltip } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction, QUICK_FILTER_THRESHOLD, matchesAllTerms } from '../../patterns'
import type { ModelOption } from './api'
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
  modelOptionKey,
  providerLabel,
  sameModel,
  switchTitle,
} from './modelChoice'
import { PickerRow } from './PickerRow'
import type { ModelChoice } from './useModelChoice'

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
  const shown = choice.models.filter((option) =>
    matchesAllTerms([option.model, option.provider ?? '', option.provider_label ?? ''], query),
  )
  const automatic = matchesAllTerms(AUTOMATIC_LABEL, query)
  const label = modelLabel(choice.current)
  const model = choice.current?.model ?? AUTOMATIC_LABEL
  const provider = choice.current ? providerLabel(choice.current) : null
  const pick = (option: ModelOption | null) => {
    setOpen(false)
    setQuery('')
    choice.pick(option)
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
            aria-label={label}
            aria-haspopup="listbox"
            title={PICKER_TITLE}
            disabled={blocked !== undefined}
            disabledReason={blocked}
          >
            <span className="tw:flex tw:max-w-40 tw:gap-1" title={label}>
              <span className="tw:truncate" title={model}>
                {model}
              </span>
              {provider && (
                <span className="tw:w-20 tw:shrink-0 tw:truncate" title={provider}>
                  · {provider}
                </span>
              )}
            </span>
          </Button>
        </Popover.Trigger>
        <Popover.Content align="end" side="top" collisionPadding={16} className="tw:w-72 tw:p-0">
          <Command loop shouldFilter={false} compact>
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
                  <PickerRow
                    value="automatic"
                    label={AUTOMATIC_LABEL}
                    hint={AUTOMATIC_HINT}
                    current={choice.current === null}
                    onPick={() => pick(null)}
                  />
                )}
                {shown.map((option) => {
                  const key = modelOptionKey(option)
                  return (
                    <PickerRow
                      key={key}
                      value={key}
                      label={option.model}
                      hint={providerLabel(option) ?? undefined}
                      current={sameModel(choice.current, option)}
                      onPick={() => pick(option)}
                    />
                  )
                })}
              </Command.List>
            </Command.Content>
          </Command>
        </Popover.Content>
      </Popover>
      <ConfirmAction
        open={choice.asking !== null}
        title={switchTitle(choice.asking?.option ?? null)}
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
