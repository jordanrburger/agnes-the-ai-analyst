import { Combobox } from '@keboola/design'
import { useMemo, useRef, type SyntheticEvent } from 'react'
import { matchesAllTerms } from '../../patterns'
import { ensurePreviewFaces } from './pageFonts'
import { familyByKey, familyOf, fontStack, namedFamilies, type FontChoice } from './typography'

interface FontOption {
  value: FontChoice
  label: string
}

interface FontGroup {
  label?: string
  items: FontOption[]
}

const LEGACY: Record<string, string> = { serif: 'Serif', sans: 'Sans' }

const LISTED = (['sans', 'serif'] as const).flatMap((category) =>
  namedFamilies(category).map(({ key }) => key),
)

const LISTED_KEYS = new Set(LISTED)

function inOwnFace(option: FontOption) {
  if (!LISTED_KEYS.has(option.value)) return option.label
  return <span style={{ fontFamily: fontStack(option.value) }}>{option.label}</span>
}

export function FontPicker({
  labelledBy,
  value,
  designFamily,
  onPick,
}: {
  labelledBy: string
  value: FontChoice
  designFamily: string | null
  onPick: (choice: FontChoice) => void
}) {
  const justFocused = useRef(false)

  const onFocusCapture = (event: SyntheticEvent) => {
    const el = event.target
    if (el instanceof HTMLInputElement) {
      ensurePreviewFaces(LISTED)
      justFocused.current = true
      el.setSelectionRange(0, el.value.length)
    }
  }

  const onClickCapture = (event: SyntheticEvent) => {
    const el = event.target
    if (el instanceof HTMLInputElement) ensurePreviewFaces(LISTED)
    if (el instanceof HTMLInputElement && justFocused.current)
      el.setSelectionRange(0, el.value.length)
    justFocused.current = false
  }

  const { items, options } = useMemo(() => {
    const defaultName =
      (designFamily ? familyByKey(designFamily)?.name : undefined) ?? familyOf('default').name
    const head: FontOption[] = [{ value: 'default', label: `Default (${defaultName})` }]
    if (Object.hasOwn(LEGACY, value)) {
      head.push({ value, label: `${LEGACY[value]} (${familyOf(value).name})` })
    }
    const groups: FontGroup[] = (
      [
        ['Sans', 'sans'],
        ['Serif', 'serif'],
      ] as const
    ).map(([label, category]) => ({
      label,
      items: namedFamilies(category).map(({ key, name }) => ({ value: key, label: name })),
    }))
    return {
      items: [{ items: head }, ...groups] as FontGroup[],
      options: [...head, ...groups.flatMap((group) => group.items)],
    }
  }, [designFamily, value])

  return (
    <div
      className="tw:contents"
      onFocusCapture={onFocusCapture}
      onClickCapture={onClickCapture}
      onPointerDownCapture={() => ensurePreviewFaces(LISTED)}
    >
      <Combobox<FontOption, FontGroup>
        aria-labelledby={labelledBy}
        items={items}
        value={options.find((option) => option.value === value) ?? options[0] ?? null}
        allowClear={false}
        empty="No font matches"
        groupToLabel={(group) => group.label ?? null}
        filter={(item, query) => matchesAllTerms(item.label, query)}
        itemToStringLabel={(item) => item.label}
        itemToLabel={inOwnFace}
        itemToSelectedLabel={inOwnFace}
        isItemEqualToValue={(a, b) => a.value === b.value}
        onValueChange={(next) => {
          if (next) onPick(next.value)
        }}
      />
    </div>
  )
}
