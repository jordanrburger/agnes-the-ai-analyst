import { Select } from '@keboola/design'
import { useEffect, useMemo, useState } from 'react'
import { DebouncedSearchInput, Note } from '../../patterns'
import { useBrand } from '../../brand'
import { DESIGN_BODY_VAR, DESIGN_HEADING_VAR, ensureFamilies } from './pageFonts'
import { familyByKey } from './typography'
import {
  swatchColours,
  useDesignSystemList,
  useInheritedDesignSystem,
  useResolvedDesignSystem,
  type DesignSystemSummary,
} from './pageDesignSystems'
import { readDesignSystem } from './pageSettings'

const NONE = 'none'
const noneLabel = (brand: string) => `None — ${brand} default styling`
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

export function useDesignFonts(ref: string | null): {
  heading: string | null
  body: string | null
} {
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

  return { heading, body }
}

export function DesignSystemRow({
  frontMatter,
  artifactId,
  onChange,
}: {
  frontMatter: string
  artifactId: string | null
  onChange: (choice: string) => void
}) {
  const brand = useBrand()
  const choice = readDesignSystem(frontMatter)
  const pinned = choice.kind === 'ref' ? choice.ref : null
  const [query, setQuery] = useState('')
  const list = useDesignSystemList(query)
  const resolved = useResolvedDesignSystem(pinned, true)
  const inheritedRef = useInheritedDesignSystem(artifactId)
  const inherited = useResolvedDesignSystem(choice.kind === 'absent' ? inheritedRef : null)

  const rows = useMemo(() => (list.data?.data ?? []).filter((row) => row.head_version), [list.data])
  const headRef = (row: DesignSystemSummary) => `${row.id}@${row.head_version}`
  const missing = pinned !== null && resolved.isError

  const items = useMemo(() => {
    const base = [
      { value: NONE, label: noneLabel(brand.full) },
      ...rows.map((row) => ({
        value: headRef(row),
        label: `${row.name ?? row.slug ?? row.id} · v${row.head_version}`,
      })),
    ]
    if (pinned !== null && !base.some((item) => item.value === pinned)) {
      const version = pinned.slice(pinned.lastIndexOf('@') + 1)
      const name = resolved.data?.name ?? 'Design system'
      base.push({
        value: pinned,
        label: missing ? `${name} · v${version} (not available)` : `${name} · v${version}`,
      })
    }
    return base
  }, [rows, pinned, resolved.data, missing, brand.full])

  const current = rows.find((row) => headRef(row) === pinned)
  const head = resolved.data?.head_version
  const newer =
    pinned !== null && head != null && head > (resolved.data?.version ?? head) ? head : null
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
        <Note tone="warn">
          The header names a design system the editor can't read. Pick one to replace it.
        </Note>
      ) : null}
      {list.isError ? (
        <Note
          tone="neutral"
          icon="danger"
          actions={[{ label: 'Retry', onClick: () => void list.refetch() }]}
        >
          Could not load design systems.
        </Note>
      ) : null}
      {missing ? (
        <div role="alert">
          <Note tone="danger">
            This design system version is not available, so publishing will fail. Pick another or
            choose None.
          </Note>
        </div>
      ) : null}
      {newer !== null && pinned !== null ? (
        <Note
          tone="neutral"
          actions={[
            {
              label: `Use v${newer}`,
              onClick: () => onChange(`${pinned.slice(0, pinned.lastIndexOf('@'))}@${newer}`),
            },
          ]}
        >
          v{resolved.data?.version} is pinned, v{newer} is available.
        </Note>
      ) : null}
      {choice.kind === 'absent' && inheritedRef !== null ? (
        <Note tone="neutral" actions={[{ label: 'Use None', onClick: () => onChange(NONE) }]}>
          Inherited from the published version: {inherited.data?.name ?? 'a design system'}. It is
          kept for reference and does not style this page.
        </Note>
      ) : null}
      {pinned === null && choice.kind !== 'other' && inheritedRef === null ? (
        <Note tone="neutral">Colours and fonts come from the design system when you publish.</Note>
      ) : null}
    </div>
  )
}
