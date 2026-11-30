import { CheckIcon } from '@keboola/design/icons'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { ROOT_TAB } from './model'

export function pageSwitchItems(
  slug: string,
  tabs: readonly { id: string; label: string }[],
  inMenu: ReadonlySet<string>,
  activeTabId: string | null,
): OverflowMenuItem[] {
  const shown = tabs.filter((tab) => tab.id !== ROOT_TAB && !inMenu.has(tab.id))
  return shown.map((tab, index) => ({
    label: tab.label,
    href: `/apps/view/${encodeURIComponent(slug)}?tab=${encodeURIComponent(tab.id)}`,
    current: tab.id === activeTabId,
    icon:
      tab.id === activeTabId ? (
        <CheckIcon aria-hidden size={16} />
      ) : (
        <span aria-hidden="true" className="tw:size-4 tw:shrink-0" />
      ),
    ...(index === 0 ? { heading: inMenu.size > 0 ? 'More pages' : 'Pages' } : {}),
  }))
}
