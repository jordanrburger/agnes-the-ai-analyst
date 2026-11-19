import {
  createContext,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from 'react'

interface TreeRoot {
  active: string | undefined
  setActive: (key: string) => void
}

export interface BranchTreeRow {
  key: string
  level: number
  setSize: number
  posInSet: number
  expanded?: boolean
  groupId: string
  tabIndex: 0 | -1
}

const TreeRootContext = createContext<TreeRoot | null>(null)
const TreeItemContext = createContext<BranchTreeRow | null>(null)
const TreeGroupContext = createContext<string | undefined>(undefined)

export interface BranchTreeItem {
  key: string
  level: number
  setSize: number
  posInSet: number
  expanded?: boolean
  label?: string
  busy?: boolean
  onActivate?: () => void
}

const ITEM = '[role="treeitem"]'
const WRAP = '[data-tree-key]'

interface Spot {
  key: string
  parent: string | undefined
  previous: string | undefined
  index: number
  siblings: string[]
}

function wrapOf(element: Element | null): HTMLElement | null {
  return element?.closest<HTMLElement>(WRAP) ?? null
}

function itemOf(wrap: Element | null): HTMLElement | null {
  if (!wrap) return null
  if (wrap.getAttribute('role') === 'treeitem') return wrap as HTMLElement
  return wrap.querySelector<HTMLElement>(ITEM)
}

function spotOf(root: HTMLElement, wrap: HTMLElement): Spot {
  const all = [...root.querySelectorAll<HTMLElement>(WRAP)]
  let previous = wrap.previousElementSibling
  while (previous && !previous.matches(WRAP)) previous = previous.previousElementSibling
  const parent = wrap.dataset.treeParent ?? ''
  return {
    key: wrap.dataset.treeKey ?? '',
    parent: parent || undefined,
    previous: (previous as HTMLElement | null)?.dataset.treeKey,
    index: all.indexOf(wrap),
    siblings: all
      .filter((item) => item.dataset.treeParent === parent)
      .map((item) => item.dataset.treeKey ?? ''),
  }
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
  const spot = useRef<Spot | null>(null)
  const focused = useRef<HTMLElement | null>(null)
  const typed = useRef({ text: '', at: 0 })
  const [active, setActive] = useState<string | undefined>(initial)
  const [seenInitial, setSeenInitial] = useState(initial)
  if (initial !== seenInitial) {
    setSeenInitial(initial)
    if (initial) setActive(initial)
  }
  const wrapFor = (key: string | undefined) =>
    key
      ? box.current?.querySelector<HTMLElement>(`${WRAP}[data-tree-key="${CSS.escape(key)}"]`)
      : null
  useLayoutEffect(() => {
    const root = box.current
    if (!root) return
    const lost =
      (document.activeElement === document.body || !document.activeElement) &&
      focused.current !== null &&
      !focused.current.isConnected
    const current = wrapFor(active)
    if (current) {
      if (lost && spot.current?.key === active) itemOf(current)?.focus()
      return
    }
    const gone = spot.current
    const all = [...root.querySelectorAll<HTMLElement>(WRAP)]
    let next: HTMLElement | null | undefined = null
    if (gone && gone.key === active) {
      const same = all[gone.index]
      const added = all.find(
        (item) =>
          item.dataset.treeParent === (gone.parent ?? '') &&
          !gone.siblings.includes(item.dataset.treeKey ?? ''),
      )
      next =
        added ??
        (same && same.dataset.treeParent === (gone.parent ?? '') ? same : null) ??
        wrapFor(gone.previous) ??
        wrapFor(gone.parent)
    }
    next = next ?? all[0]
    const key = next?.dataset.treeKey
    if (!key) return
    setActive(key)
    if (lost && gone && gone.key === active) {
      spot.current = spotOf(root, next as HTMLElement)
      itemOf(next as HTMLElement)?.focus()
    }
  }, [active, children])
  const leave = () => {
    spot.current = null
    focused.current = null
  }
  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      if (!box.current?.contains(event.target as Node)) leave()
    }
    document.addEventListener('pointerdown', onPointerDown, true)
    return () => document.removeEventListener('pointerdown', onPointerDown, true)
  }, [])
  const focusWrap = (wrap: Element | null | undefined) => {
    itemOf(wrap ?? null)?.focus()
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return
    const wrap = wrapOf(event.target as Element)
    const item = itemOf(wrap)
    if (!wrap || !item) return
    const all = [...(box.current?.querySelectorAll<HTMLElement>(WRAP) ?? [])]
    const at = all.indexOf(wrap)
    const key = wrap.dataset.treeKey ?? ''
    const expanded = item.getAttribute('aria-expanded')
    let handled = true
    if (event.key === 'ArrowDown') focusWrap(all[at + 1])
    else if (event.key === 'ArrowUp') focusWrap(all[at - 1])
    else if (event.key === 'Home') focusWrap(all[0])
    else if (event.key === 'End') focusWrap(all[all.length - 1])
    else if (event.key === 'ArrowRight') {
      if (expanded === 'false') onExpand(key, true)
      else if (expanded === 'true') focusWrap(all[at + 1])
    } else if (event.key === 'ArrowLeft') {
      if (expanded === 'true') onExpand(key, false)
      else focusWrap(wrapFor(wrap.dataset.treeParent))
    } else if (/^[\p{L}\p{N}]$/u.test(event.key)) {
      const now = Date.now()
      typed.current = {
        text: (now - typed.current.at < 700 ? typed.current.text : '') + event.key.toLowerCase(),
        at: now,
      }
      const text = typed.current.text
      const order = [...all.slice(at + 1), ...all.slice(0, at + 1)]
      const found = order.find((candidate) =>
        (candidate.querySelector('.list-row__title')?.textContent ?? '')
          .trim()
          .toLowerCase()
          .startsWith(text),
      )
      if (found) focusWrap(found)
      else handled = false
    } else handled = false
    if (handled) {
      event.preventDefault()
      event.stopPropagation()
    }
  }
  const onMouseDown = (event: MouseEvent<HTMLDivElement>) => {
    const target = event.target as Element
    if (!target.closest('.list-row__action')) return
    const item = itemOf(wrapOf(target))
    if (!item) return
    event.preventDefault()
    item.focus()
  }
  return (
    <TreeRootContext.Provider value={{ active, setActive }}>
      <div
        ref={box}
        className={className ? `branch-list ${className}` : 'branch-list'}
        data-tree-root=""
        data-tree=""
        role="tree"
        aria-label={label}
        onKeyDown={onKeyDown}
        onMouseDown={onMouseDown}
        onFocus={(event) => {
          const wrap = wrapOf(event.target as Element)
          if (!wrap || !box.current) return
          focused.current = event.target as HTMLElement
          spot.current = spotOf(box.current, wrap)
          setActive(spot.current.key)
        }}
        onBlur={(event) => {
          const next = event.relatedTarget as Node | null
          if (next && box.current?.contains(next)) return
          const left = event.target as HTMLElement
          window.setTimeout(() => {
            if (!left.isConnected || box.current?.contains(document.activeElement)) return
            leave()
          }, 0)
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
  const groupId = useContext(TreeGroupContext)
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
      id={tree === 'group' ? groupId : undefined}
      data-tree={tree === 'group' ? '' : undefined}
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
  style,
  children,
}: {
  current?: boolean
  through?: boolean
  tree?: BranchTreeItem
  style?: CSSProperties
  children: ReactNode
}) {
  const root = useContext(TreeRootContext)
  const parent = useContext(TreeItemContext)
  const groupId = useId()
  if (!tree)
    return (
      <div
        className="branch-list__item"
        data-current={current || undefined}
        data-through={through || undefined}
      >
        {children}
      </div>
    )
  const tabIndex = root?.active === tree.key ? 0 : -1
  const own = tree.onActivate !== undefined || tree.busy === true
  const row: BranchTreeRow = {
    key: tree.key,
    level: tree.level,
    setSize: tree.setSize,
    posInSet: tree.posInSet,
    expanded: tree.expanded,
    groupId,
    tabIndex,
  }
  return (
    <div
      className="branch-list__item"
      data-current={current || undefined}
      data-through={through || undefined}
      data-tree-key={tree.key}
      data-tree-parent={parent?.key ?? ''}
      style={style}
      role={own ? 'treeitem' : 'none'}
      tabIndex={own ? tabIndex : undefined}
      aria-label={own ? tree.label : undefined}
      aria-level={own ? tree.level : undefined}
      aria-setsize={own ? tree.setSize : undefined}
      aria-posinset={own ? tree.posInSet : undefined}
      aria-busy={own && tree.busy ? true : undefined}
      onKeyDown={
        own && tree.onActivate
          ? (event) => {
              if (event.target !== event.currentTarget) return
              if (event.key !== 'Enter' && event.key !== ' ') return
              event.preventDefault()
              tree.onActivate?.()
            }
          : undefined
      }
    >
      <TreeItemContext.Provider value={own ? null : row}>
        <TreeGroupContext.Provider value={groupId}>{children}</TreeGroupContext.Provider>
      </TreeItemContext.Provider>
    </div>
  )
}

export function useBranchTreeRow(): BranchTreeRow | null {
  return useContext(TreeItemContext)
}
