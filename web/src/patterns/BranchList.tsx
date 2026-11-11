import {
  createContext,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react'

interface TreeRoot {
  active: string | undefined
  setActive: (key: string) => void
}

const TreeRootContext = createContext<TreeRoot | null>(null)
const TreeItemContext = createContext<string | null>(null)

export interface BranchTreeItem {
  key: string
  label: string
  level: number
  setSize: number
  posInSet: number
  expanded?: boolean
}

const ITEM = '[role="treeitem"]'

function itemRow(item: Element): HTMLElement | null {
  return item.querySelector<HTMLElement>('.list-row__main')
}

function ownerItem(element: Element | null): HTMLElement | null {
  return element?.closest<HTMLElement>(ITEM) ?? null
}

function TreeRootList({
  label,
  className,
  active: initial,
  onExpand,
  children,
}: {
  label: string
  className?: string
  active?: string
  onExpand: (key: string, open: boolean) => void
  children: ReactNode
}) {
  const box = useRef<HTMLDivElement>(null)
  const [active, setActive] = useState<string | undefined>(initial)
  const [seenInitial, setSeenInitial] = useState(initial)
  if (initial !== seenInitial) {
    setSeenInitial(initial)
    if (initial) setActive(initial)
  }
  useLayoutEffect(() => {
    const root = box.current
    if (!root) return
    const keyed = (key: string | undefined) =>
      key ? root.querySelector(`${ITEM}[data-tree-key="${CSS.escape(key)}"]`) : null
    if (keyed(active)) return
    const first = root.querySelector<HTMLElement>(ITEM)?.dataset.treeKey
    if (first && first !== active) setActive(first)
  }, [active, children])
  const items = () => [...(box.current?.querySelectorAll<HTMLElement>(ITEM) ?? [])]
  const focusItem = (item: Element | null | undefined) => {
    if (item) itemRow(item)?.focus()
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return
    const item = ownerItem(event.target as Element)
    if (!item || itemRow(item) !== event.target) return
    const all = items()
    const at = all.indexOf(item)
    const key = item.dataset.treeKey ?? ''
    const expanded = item.getAttribute('aria-expanded')
    let handled = true
    if (event.key === 'ArrowDown') focusItem(all[at + 1])
    else if (event.key === 'ArrowUp') focusItem(all[at - 1])
    else if (event.key === 'Home') focusItem(all[0])
    else if (event.key === 'End') focusItem(all[all.length - 1])
    else if (event.key === 'ArrowRight') {
      if (expanded === 'false') onExpand(key, true)
      else if (expanded === 'true') focusItem(item.querySelector(`[role="group"] ${ITEM}`))
    } else if (event.key === 'ArrowLeft') {
      if (expanded === 'true') onExpand(key, false)
      else focusItem(ownerItem(item.parentElement))
    } else handled = false
    if (handled) event.preventDefault()
  }
  return (
    <TreeRootContext.Provider value={{ active, setActive }}>
      <div
        ref={box}
        className={className ? `branch-list ${className}` : 'branch-list'}
        data-tree-root=""
        role="tree"
        aria-label={label}
        onKeyDown={onKeyDown}
        onFocus={(event) => {
          const key = ownerItem(event.target as Element)?.dataset.treeKey
          if (key) setActive(key)
        }}
      >
        {children}
      </div>
    </TreeRootContext.Provider>
  )
}

export function BranchList({
  label,
  className,
  tree,
  active,
  onExpand,
  children,
}: {
  label: string
  className?: string
  tree?: 'root' | 'group'
  active?: string
  onExpand?: (key: string, open: boolean) => void
  children: ReactNode
}) {
  if (tree === 'root')
    return (
      <TreeRootList
        label={label}
        className={className}
        active={active}
        onExpand={onExpand ?? (() => undefined)}
      >
        {children}
      </TreeRootList>
    )
  return (
    <div
      className={className ? `branch-list ${className}` : 'branch-list'}
      role="group"
      aria-label={label}
    >
      {children}
    </div>
  )
}

export function BranchItem({
  current = false,
  through = false,
  tree,
  children,
}: {
  current?: boolean
  through?: boolean
  tree?: BranchTreeItem
  children: ReactNode
}) {
  const body = (
    <div
      className="branch-list__item"
      data-current={current || undefined}
      data-through={through || undefined}
      data-tree-key={tree?.key}
      role={tree ? 'treeitem' : undefined}
      aria-label={tree?.label}
      aria-level={tree?.level}
      aria-setsize={tree?.setSize}
      aria-posinset={tree?.posInSet}
      aria-expanded={tree?.expanded}
    >
      {children}
    </div>
  )
  return tree ? <TreeItemContext.Provider value={tree.key}>{body}</TreeItemContext.Provider> : body
}

export function useBranchTabIndex(): 0 | -1 | undefined {
  const root = useContext(TreeRootContext)
  const key = useContext(TreeItemContext)
  if (!root || key === null) return undefined
  return root.active === key ? 0 : -1
}
