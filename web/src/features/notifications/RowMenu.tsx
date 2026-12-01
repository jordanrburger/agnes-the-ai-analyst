import { Button, Sheet } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import type { NotificationItem } from './api'
import { copyShortcut, readToggleLabel, type RowActions, type RowMenuTarget } from './rowActions'

const HINT = { marginLeft: 'auto', paddingLeft: 16, fontSize: 11, color: 'var(--ds-text-muted)' }
const DANGER = { color: 'var(--ds-accent-danger-ink)' }

function hasPage(item: NotificationItem): boolean {
  return Boolean(item.url)
}

export function RowMenu({
  target,
  actions,
  onClose,
}: {
  target: RowMenuTarget | null
  actions: RowActions
  onClose: () => void
}) {
  if (!target) return null
  const { item, x, y } = target
  return (
    <DropdownMenu open onOpenChange={(open) => !open && onClose()}>
      <DropdownMenu.Trigger asChild>
        <span
          aria-hidden
          style={{
            position: 'fixed',
            left: x,
            top: y,
            width: 1,
            height: 1,
            pointerEvents: 'none',
          }}
        />
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start" aria-label="Row actions">
        <DropdownMenu.Item onSelect={() => actions.toggleRead(item)}>
          {readToggleLabel(item)}
          <span style={HINT}>U</span>
        </DropdownMenu.Item>
        {hasPage(item) && (
          <DropdownMenu.Item onSelect={() => actions.openFull(item)}>
            Open full page
            <span style={HINT}>O</span>
          </DropdownMenu.Item>
        )}
        <DropdownMenu.Item onSelect={() => actions.copyLink(item)}>
          Copy link
          <span style={HINT}>{copyShortcut()}</span>
        </DropdownMenu.Item>
        {actions.canRemove && (
          <DropdownMenu.Item style={DANGER} onSelect={() => actions.remove(item)}>
            Delete
            <span style={HINT}>⌫</span>
          </DropdownMenu.Item>
        )}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

const SHEET_BUTTON = { justifyContent: 'flex-start', minHeight: 44, width: '100%' } as const

export function RowSheet({
  item,
  actions,
  onClose,
}: {
  item: NotificationItem | null
  actions: RowActions
  onClose: () => void
}) {
  const run = (action: (item: NotificationItem) => void) => {
    if (!item) return
    onClose()
    action(item)
  }
  return (
    <Sheet open={item !== null} onOpenChange={(open) => !open && onClose()}>
      <Sheet.Content side="bottom">
        <Sheet.Header title={item?.title ?? 'Notification'} />
        <Sheet.Body>
          <div className="tw:flex tw:flex-col tw:gap-1">
            {item && (
              <Button
                type="button"
                variant="invisible"
                style={SHEET_BUTTON}
                onClick={() => run(actions.toggleRead)}
              >
                {readToggleLabel(item)}
              </Button>
            )}
            {item && hasPage(item) && (
              <Button
                type="button"
                variant="invisible"
                style={SHEET_BUTTON}
                onClick={() => run(actions.openFull)}
              >
                Open full page
              </Button>
            )}
            <Button
              type="button"
              variant="invisible"
              style={SHEET_BUTTON}
              onClick={() => run(actions.copyLink)}
            >
              Copy link
            </Button>
            {actions.canRemove && (
              <Button
                type="button"
                variant="invisible"
                style={{ ...SHEET_BUTTON, ...DANGER }}
                onClick={() => run(actions.remove)}
              >
                Delete
              </Button>
            )}
          </div>
        </Sheet.Body>
      </Sheet.Content>
    </Sheet>
  )
}
