import { ButtonInline, Checkbox, SearchInput, Select } from '@keboola/design'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Note } from './Note'
import { SkeletonBlock } from './PageSkeleton'
import { matchesAllTerms } from './quickFilter'
import './patterns.css'

export interface TreeNode {
  id: string
  name: string
  branch?: boolean
  selectable?: boolean
  meta?: ReactNode
  badges?: ReactNode
}

export interface TreePick {
  node: TreeNode
  trail: readonly TreeNode[]
  path: string
}

export interface TreeSearchResult {
  matches: { node: TreeNode; path: string }[]
  notice?: ReactNode
}

export interface TreeSearch {
  modes: readonly { value: string; label: string }[]
  minLength?: number
  run: (term: string, mode: string, trail: readonly TreeNode[]) => Promise<TreeSearchResult>
}

export interface TreePickerProps {
  label: string
  rootLabel: string
  noun: { one: string; other: string }
  load: (trail: readonly TreeNode[]) => Promise<TreeNode[]>
  search?: TreeSearch
  selected: ReadonlySet<string>
  onToggle: (pick: TreePick, on: boolean) => Promise<unknown> | void
  rowExtra?: (pick: TreePick, checked: boolean) => ReactNode
}

type Loaded<T> =
  | { state: 'loading' }
  | { state: 'ready'; value: T }
  | { state: 'error'; message: string }

const SEARCH_DELAY_MS = 300

function messageOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : 'Something went wrong.'
}

function pathOf(trail: readonly TreeNode[], node: TreeNode): string {
  return [...trail, node].map((n) => n.name).join(' / ')
}

export function TreePicker({
  label,
  rootLabel,
  noun,
  load,
  search,
  selected,
  onToggle,
  rowExtra,
}: TreePickerProps) {
  const [trail, setTrail] = useState<readonly TreeNode[]>([])
  const [level, setLevel] = useState<Loaded<TreeNode[]>>({ state: 'loading' })
  const [reload, setReload] = useState(0)
  const [term, setTerm] = useState('')
  const [mode, setMode] = useState(search?.modes[0]?.value ?? '')
  const [found, setFound] = useState<Loaded<TreeSearchResult> | null>(null)
  const [pending, setPending] = useState<ReadonlySet<string>>(new Set())
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({})
  const loadRef = useRef(load)
  loadRef.current = load
  const searchRef = useRef(search)
  searchRef.current = search

  const minLength = search?.minLength ?? 2
  const query = term.trim()
  const remote = Boolean(search) && query.length >= minLength

  useEffect(() => {
    let live = true
    setLevel({ state: 'loading' })
    loadRef.current(trail).then(
      (nodes) => live && setLevel({ state: 'ready', value: nodes }),
      (error: unknown) => live && setLevel({ state: 'error', message: messageOf(error) }),
    )
    return () => {
      live = false
    }
  }, [trail, reload])

  useEffect(() => {
    const run = searchRef.current?.run
    if (!remote || !run) {
      setFound(null)
      return
    }
    let live = true
    setFound({ state: 'loading' })
    const timer = setTimeout(() => {
      run(query, mode, trail).then(
        (result) => live && setFound({ state: 'ready', value: result }),
        (error: unknown) => live && setFound({ state: 'error', message: messageOf(error) }),
      )
    }, SEARCH_DELAY_MS)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [remote, query, mode, trail])

  const open = (next: readonly TreeNode[]) => {
    setTerm('')
    setTrail(next)
  }

  const toggle = (pick: TreePick, on: boolean) => {
    const id = pick.node.id
    setRowErrors(({ [id]: _, ...rest }) => rest)
    const result = onToggle(pick, on)
    if (!result) return
    setPending((current) => new Set(current).add(id))
    result
      .catch((error: unknown) =>
        setRowErrors((current) => ({ ...current, [id]: messageOf(error) })),
      )
      .finally(() =>
        setPending((current) => {
          const next = new Set(current)
          next.delete(id)
          return next
        }),
      )
  }

  const renderRow = (pick: TreePick, title: ReactNode, opensTo?: readonly TreeNode[]) => {
    const { node } = pick
    const checked = selected.has(node.id)
    const error = rowErrors[node.id]
    return (
      <li key={node.id} className="tree-picker__row">
        <div className="tree-picker__line">
          {node.selectable === false ? (
            <span className="tree-picker__gap" aria-hidden="true" />
          ) : (
            <Checkbox
              aria-label={`Select ${pick.path}`}
              checked={checked}
              disabled={pending.has(node.id)}
              onCheckedChange={(on: boolean) => toggle(pick, on)}
            />
          )}
          <span className="tree-picker__name">
            {opensTo ? (
              <ButtonInline
                color="link"
                className="pattern-hit"
                aria-label={`Open ${node.name}`}
                onClick={() => open(opensTo)}
              >
                {title}
              </ButtonInline>
            ) : (
              title
            )}
          </span>
          {node.meta && <span className="tree-picker__meta">{node.meta}</span>}
          {node.badges && <span className="tree-picker__badges">{node.badges}</span>}
          {rowExtra && <span className="tree-picker__extra">{rowExtra(pick, checked)}</span>}
        </div>
        {error && (
          <p className="tree-picker__error" role="alert">
            {error}
          </p>
        )}
      </li>
    )
  }

  const renderLevel = () => {
    if (level.state === 'loading')
      return <SkeletonBlock label={`Loading ${noun.other}`} lines={4} />
    if (level.state === 'error')
      return (
        <Note tone="warn" action={{ label: 'Try again', onClick: () => setReload((n) => n + 1) }}>
          {level.message}
        </Note>
      )
    const nodes = query ? level.value.filter((n) => matchesAllTerms(n.name, query)) : level.value
    if (level.value.length === 0) return <p className="tree-picker__empty">Nothing here.</p>
    if (nodes.length === 0)
      return <p className="tree-picker__empty">{`No ${noun.other} match “${query}”.`}</p>
    return (
      <ul
        className="tree-picker__rows"
        aria-label={`${noun.other} in ${trail.at(-1)?.name ?? rootLabel}`}
      >
        {nodes.map((node) =>
          renderRow(
            { node, trail, path: pathOf(trail, node) },
            node.name,
            node.branch ? [...trail, node] : undefined,
          ),
        )}
      </ul>
    )
  }

  const renderFound = (result: Loaded<TreeSearchResult>) => {
    if (result.state === 'loading')
      return <SkeletonBlock label={`Searching ${noun.other}`} lines={3} />
    if (result.state === 'error') return <Note tone="warn">{result.message}</Note>
    const { matches, notice } = result.value
    const open = matches.filter((m) => m.node.selectable !== false && !selected.has(m.node.id))
    return (
      <>
        {notice && <Note tone="neutral">{notice}</Note>}
        {matches.length === 0 ? (
          <p className="tree-picker__empty">{`No ${noun.other} matched “${query}”.`}</p>
        ) : (
          <>
            <div className="tree-picker__found">
              <span role="status">
                {matches.length.toLocaleString('en-US')}{' '}
                {matches.length === 1 ? noun.one : noun.other} found
              </span>
              {open.length > 1 && (
                <ButtonInline
                  color="link"
                  className="pattern-hit"
                  onClick={() =>
                    open.forEach((m) => toggle({ node: m.node, trail, path: m.path }, true))
                  }
                >
                  {`Select all ${open.length.toLocaleString('en-US')}`}
                </ButtonInline>
              )}
            </div>
            <ul className="tree-picker__rows" aria-label={`${noun.other} found`}>
              {matches.map((m) => renderRow({ node: m.node, trail, path: m.path }, m.path))}
            </ul>
          </>
        )}
      </>
    )
  }

  return (
    <section className="tree-picker" aria-label={label}>
      <nav className="tree-picker__crumbs" aria-label="Location">
        <ol>
          {[{ id: '', name: rootLabel }, ...trail].map((node, index) => {
            const last = index === trail.length
            return (
              <li key={node.id || 'root'}>
                {last ? (
                  <span aria-current="location">{node.name}</span>
                ) : (
                  <ButtonInline
                    color="link"
                    className="pattern-hit"
                    onClick={() => open(trail.slice(0, index))}
                  >
                    {node.name}
                  </ButtonInline>
                )}
              </li>
            )
          })}
        </ol>
      </nav>
      <div className="tree-picker__toolbar">
        <SearchInput
          type="search"
          sizing="medium"
          className="tree-picker__search"
          placeholder={search ? `Search ${noun.other} below here` : `Filter ${noun.other}`}
          aria-label={search ? `Search ${noun.other}` : `Filter ${noun.other}`}
          autoComplete="off"
          value={term}
          disableDebounce
          allowClear
          onValueChange={setTerm}
        />
        {search && search.modes.length > 1 && (
          <Select
            aria-label="Match"
            items={search.modes.map((m) => ({ value: m.value, label: m.label }))}
            value={mode}
            onValueChange={(next: string) => setMode(next)}
          />
        )}
      </div>
      {found ? renderFound(found) : renderLevel()}
    </section>
  )
}
