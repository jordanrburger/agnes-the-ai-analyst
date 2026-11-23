import { useMutation } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { toast } from '../../patterns/toast'
import { navPinsApi } from './api'
import { findPin, limitReason } from './model'
import type { NavPinTarget } from './types'
import { useNavPins, useRefreshNavPins } from './useNavPins'

interface PinMenuInput {
  enabled: boolean
  slug: string
  appName: string
  tabs: { id: string; label: string }[]
}

export function usePinMenu({ enabled, slug, appName, tabs }: PinMenuInput): OverflowMenuItem[] {
  const { api } = useRouteContext({ from: '__root__' })
  const client = navPinsApi(api)
  const refresh = useRefreshNavPins()
  const list = useNavPins(enabled)

  const create = useMutation({
    mutationFn: (input: { target: NavPinTarget; name: string }) => client.create(input.target),
    onSuccess: (_pin, input) => {
      void refresh()
      toast.success(`Pinned ${input.name} to the menu`)
    },
  })

  const remove = useMutation({
    mutationFn: (input: { id: string; target: NavPinTarget; name: string }) =>
      client.remove(input.id),
    onSuccess: (_result, input) => {
      void refresh()
      toast.success(`Unpinned ${input.name}`, {
        action: {
          label: 'Undo',
          onClick: () => create.mutate({ target: input.target, name: input.name }),
        },
      })
    },
  })

  if (!enabled || list.data === undefined) return []
  const { pins, limit } = list.data
  const full = limitReason(pins, limit)
  const busy = create.isPending || remove.isPending

  const entry = (
    target: NavPinTarget,
    name: string,
    labels: [string, string],
  ): OverflowMenuItem => {
    const existing = findPin(pins, target)
    if (existing) {
      return {
        label: labels[1],
        disabled: busy,
        onSelect: () => remove.mutate({ id: existing.id, target, name }),
      }
    }
    return {
      label: labels[0],
      disabled: busy || full !== undefined,
      disabledReason: full,
      onSelect: () => create.mutate({ target, name }),
    }
  }

  const items: OverflowMenuItem[] = [
    entry({ kind: 'app', app_slug: slug }, appName, ['Pin app to menu', 'Unpin app']),
  ]
  for (const tab of tabs) {
    items.push(
      entry({ kind: 'app_tab', app_slug: slug, tab_id: tab.id }, `${appName} · ${tab.label}`, [
        `Pin "${tab.label}" to menu`,
        `Unpin "${tab.label}"`,
      ]),
    )
  }
  return items
}
