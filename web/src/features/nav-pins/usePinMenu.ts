import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { findPin, limitReason } from './model'
import type { NavPinTarget } from './types'
import { useNavPins } from './useNavPins'
import { usePinMutations } from './usePinMutations'

interface PinMenuInput {
  enabled: boolean
  slug: string
  appName: string
  tabs: { id: string; label: string }[]
  listed?: { label: string; tabs: { id: string; label: string }[] } | null
}

export function usePinMenu({
  enabled,
  slug,
  appName,
  tabs,
  listed = null,
}: PinMenuInput): OverflowMenuItem[] {
  const list = useNavPins(enabled)
  const { create, remove } = usePinMutations()

  if (!enabled || list.data === undefined) return []
  const { pins, limit } = list.data
  const full = limitReason(pins, limit)
  const busy = create.isPending || remove.isPending

  const entry = (
    target: NavPinTarget,
    name: string,
    labels: [string, string],
    undo = true,
  ): OverflowMenuItem => {
    const existing = findPin(pins, target)
    if (existing) {
      return {
        label: labels[1],
        disabled: busy,
        onSelect: () => remove.mutate({ id: existing.id, target, name, undo }),
      }
    }
    return {
      label: labels[0],
      disabled: busy || full !== undefined,
      disabledReason: full,
      onSelect: () => create.mutate({ target, name }),
    }
  }

  const appTarget: NavPinTarget = { kind: 'app', app_slug: slug }
  const items: OverflowMenuItem[] =
    listed && !findPin(pins, appTarget)
      ? []
      : [entry(appTarget, appName, ['Pin app to menu', 'Unpin app'])]
  for (const tab of tabs) {
    items.push(
      entry({ kind: 'app_tab', app_slug: slug, tab_id: tab.id }, `${appName} · ${tab.label}`, [
        `Pin "${tab.label}" to menu`,
        `Unpin "${tab.label}"`,
      ]),
    )
  }
  const known = new Set([...tabs, ...(listed?.tabs ?? [])].map((tab) => tab.id))
  for (const pin of pins) {
    if (pin.app_slug !== slug || pin.kind !== 'app_tab' || known.has(pin.tab_id ?? '')) continue
    const label = pin.tab_label ?? pin.tab_id ?? ''
    items.push(
      entry(
        { kind: 'app_tab', app_slug: slug, tab_id: pin.tab_id },
        `${appName} · ${label}`,
        ['', `Remove old pin "${label}"`],
        false,
      ),
    )
  }
  if (listed && listed.tabs.length > 0) {
    for (const tab of listed.tabs) {
      const target: NavPinTarget = { kind: 'app_tab', app_slug: slug, tab_id: tab.id }
      if (findPin(pins, target))
        items.push(
          entry(target, `${appName} · ${tab.label}`, ['', `Remove old pin "${tab.label}"`]),
        )
    }
    items.push({
      label: `Pages in ${listed.label} are already in the menu`,
      disabled: true,
      separator: true,
    })
  }
  return items
}
