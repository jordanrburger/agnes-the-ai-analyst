import { Button, Select } from '@keboola/design'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { DebouncedSearchInput } from '../../patterns'
import { DESIGN_BODY_VAR, DESIGN_HEADING_VAR, ensureFamilies } from './pageFonts'
import { familyByKey } from './typography'
import {
  swatchColours,
  useDesignSystemList,
  useResolvedDesignSystem,
  type DesignSystemSummary,
} from './pageDesignSystems'
import { readDesignSystem } from './pageSettings'

const NONE = 'none'
const SEARCH_FROM = 6

function Swatches({ colours }: { colours: string[] }) {
  if (colours.length === 0) return null
  return (
    <span aria-hidden className="tw:flex tw:gap-1">
      {colours.map((colour, index) => (
        <span
          key={`${colour}-${index}`}
          className="tw:size-4 tw:rounded-full"
          style={{ background: colour, boxShadow: 'inset 0 0 0 1px var(--ds-border)' }}
        />
      ))}
    </span>
  )
}

function Note({ tone, children }: { tone?: 'error'; children: ReactNode }) {
  return (
    <p
      role={tone === 'error' ? 'alert' : undefined}
      className="tw:m-0 tw:text-xs"
      style={{ color: tone === 'error' ? 'var(--ds-text-danger)' : 'var(--ds-text-secondary)' }}
    >
      {children}
    </p>
  )
}

export function useDesignFonts(ref: string | null): void {
  const resolved = useResolvedDesignSystem(ref)
  const fonts = ref !== null ? resolved.data?.page_fonts : undefined
  const heading = fonts?.heading ?? null
  const body = fonts?.body ?? null

  useEffect(() => {
    ensureFamilies([heading, body].filter((key): key is string => key !== null))
  }, [heading, body])

  useEffect(() => {
    const root = document.documentElement
    const apply = (name: string, key: string | null) => {
      if (key === null) root.style.removeProperty(name)
      else {
        const stack = familyByKey(key)?.stack
        if (stack) root.style.setProperty(name, stack)
        else root.style.removeProperty(name)
      }
    }
    apply(DESIGN_HEADING_VAR, heading)
    apply(DESIGN_BODY_VAR, body)
    return () => {
      root.style.removeProperty(DESIGN_HEADING_VAR)
      root.style.removeProperty(DESIGN_BODY_VAR)
    }
  }, [heading, body])
}

export function DesignSystemRow({
  frontMatter,
  onChange,
}: {
  frontMatter: string
  onChange: (choice: string) => void
}) {
  const choice = readDesignSystem(frontMatter)
  const pinned = choice.kind === 'ref' ? choice.ref : null
  const [query, setQuery] = useState('')
  const list = useDesignSystemList(query)
  const resolved = useResolvedDesignSystem(pinned)

  const rows = useMemo(() => (list.data?.data ?? []).filter((row) => row.head_version), [list.data])
  const headRef = (row: DesignSystemSummary) => `${row.id}@${row.head_version}`

  const items = useMemo(() => {
    const base = [
      { value: NONE, label: 'None (Agnes default look)' },
      ...rows.map((row) => ({
        value: headRef(row),
        label: `${row.name ?? row.slug ?? row.id} · v${row.head_version}`,
      })),
    ]
    if (pinned !== null && !base.some((item) => item.value === pinned)) {
      const version = pinned.slice(pinned.lastIndexOf('@') + 1)
      const name = resolved.data?.name ?? 'Pinned design system'
      base.push({ value: pinned, label: `${name} · v${version}` })
    }
    return base
  }, [rows, pinned, resolved.data])

  const current = rows.find((row) => headRef(row) === pinned)
  const newer =
    pinned !== null && resolved.data?.head_version != null
      ? resolved.data.head_version > resolved.data.version
        ? resolved.data.head_version
        : null
      : null
  const missing = pinned !== null && resolved.isError
  const showSearch = query !== '' || (list.data?.data.length ?? 0) > SEARCH_FROM

  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <span
        id="page-design-system"
        className="tw:text-sm"
        style={{ color: 'var(--ds-text-secondary)' }}
      >
        Design system
      </span>
      {showSearch ? (
        <DebouncedSearchInput
          q={query}
          label="Search design systems"
          placeholder="Search design systems"
          onCommit={setQuery}
        />
      ) : null}
      <Select
        aria-labelledby="page-design-system"
        items={items}
        value={pinned ?? NONE}
        onValueChange={onChange}
      />
      <Swatches colours={swatchColours(current)} />
      {choice.kind === 'other' ? (
        <Note tone="error">
          The header names a design system the editor can't read. Pick one to replace it.
        </Note>
      ) : null}
      {list.isError ? (
        <Note tone="error">
          Could not load design systems.{' '}
          <Button
            type="button"
            variant="invisible"
            size="small"
            onClick={() => void list.refetch()}
          >
            Try again
          </Button>
        </Note>
      ) : null}
      {missing ? (
        <Note tone="error">
          This design system version is not available. Pick another or choose None, or publishing
          will fail.
        </Note>
      ) : null}
      {newer !== null && pinned !== null ? (
        <Note>
          v{resolved.data?.version} pinned, v{newer} available.{' '}
          <Button
            type="button"
            variant="invisible"
            size="small"
            onClick={() => onChange(`${pinned.slice(0, pinned.lastIndexOf('@'))}@${newer}`)}
          >
            Use v{newer}
          </Button>
        </Note>
      ) : null}
      {pinned === null && choice.kind !== 'other' ? (
        <Note>Colours and bundled fonts come from the design system when you publish.</Note>
      ) : null}
    </div>
  )
}
