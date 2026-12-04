import { Button, Command, Popover, Tooltip } from '@keboola/design'
import { Hand } from '@keboola/design/icons'
import { useState } from 'react'
import type { ApprovalLevel } from '../me-profile/api'
import {
  APPROVAL_LEVEL_ALWAYS_ASKS,
  APPROVAL_LEVEL_HINTS,
  APPROVAL_LEVEL_NAMES,
} from '../me-profile/approvalLevelOptions'
import { PickerRow } from './PickerRow'
import type { ChatApprovalLevel } from './useChatApprovalLevel'

const TITLE = 'Agent approvals'
const LOAD_FAILED = 'Your approval level could not be loaded. Reload the page to try again.'

const hintOf = (level: ApprovalLevel) => {
  const hint = APPROVAL_LEVEL_HINTS[level]
  return hint.charAt(0).toUpperCase() + hint.slice(1)
}

export const ApprovalLevelPicker = ({
  level,
  failed,
}: {
  level: ChatApprovalLevel | null
  failed: boolean
}) => {
  const [open, setOpen] = useState(false)
  if (failed)
    return (
      <Button
        variant="invisible"
        size="small"
        aria-label={TITLE}
        disabled
        disabledReason={LOAD_FAILED}
      >
        <Hand aria-hidden size={16} />
      </Button>
    )
  if (!level) return null
  const following = level.scope === 'agent' && level.override === null
  const resettable = level.scope === 'agent' && !following
  if (level.options.length + (resettable ? 1 : 0) < 2) return null
  const pick = (next: ApprovalLevel | null) => {
    setOpen(false)
    if (level.scope === 'agent' ? next === level.override : next === level.effective) return
    level.pick(next)
  }
  const name = APPROVAL_LEVEL_NAMES[level.effective]
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (next) level.refresh()
      }}
    >
      <Tooltip
        tooltip={open || level.saving ? undefined : `${TITLE}: ${name}`}
        variant="action"
        placement="top"
        triggerAsChild
      >
        <Popover.Trigger asChild>
          <Button
            variant="invisible"
            size="small"
            aria-haspopup="listbox"
            aria-label={`${TITLE}: ${name}`}
            disabled={level.saving}
            disabledReason={level.saving ? 'Saving your choice…' : undefined}
          >
            <Hand aria-hidden size={16} />
          </Button>
        </Popover.Trigger>
      </Tooltip>
      <Popover.Content align="end" side="top" collisionPadding={16} className="tw:w-80 tw:p-0">
        <Command loop shouldFilter={false} compact>
          <Command.Content>
            <Command.List aria-label={TITLE}>
              {level.scope === 'agent' && (
                <PickerRow
                  value="default"
                  label="Use my default"
                  hint="My choice in Settings › Access"
                  current={following}
                  onPick={() => pick(null)}
                />
              )}
              {level.options.map((option) => (
                <PickerRow
                  key={option.value}
                  value={option.value}
                  label={APPROVAL_LEVEL_NAMES[option.value]}
                  hint={hintOf(option.value)}
                  current={!following && level.effective === option.value}
                  onPick={() => pick(option.value)}
                />
              ))}
            </Command.List>
          </Command.Content>
        </Command>
        <p className="tw:m-0 tw:border-t tw:border-border tw:px-3 tw:py-2 tw:text-xs tw:text-muted-foreground">
          {level.scope === 'agent'
            ? `For this agent only. ${APPROVAL_LEVEL_ALWAYS_ASKS}`
            : `For my chats and every agent without its own choice. ${APPROVAL_LEVEL_ALWAYS_ASKS}`}
        </p>
      </Popover.Content>
    </Popover>
  )
}
