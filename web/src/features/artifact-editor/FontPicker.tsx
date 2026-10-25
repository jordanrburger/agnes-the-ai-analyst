import { Combobox } from '@keboola/design'
import { useMemo, type SyntheticEvent } from 'react'
import { matchesAllTerms } from '../../patterns'
import { familyByKey, familyOf, namedFamilies, type FontChoice } from './typography'

interface FontOption {
  value: FontChoice
  label: string
}

interface FontGroup {
  label?: string
  items: FontOption[]
}

const LEGACY: Record<string, string> = { serif: 'Serif', sans: 'Sans' }

function selectText(event: SyntheticEvent) {
  const el = event.target
  if (el instanceof HTMLInputElement) el.setSelectionRange(0, el.value.length)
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
    <div style={{ display: 'contents' }} onFocusCapture={selectText} onClickCapture={selectText}>
      <Combobox<FontOption, FontGroup>
        aria-labelledby={labelledBy}
        items={items}
        value={options.find((option) => option.value === value) ?? options[0] ?? null}
        allowClear={false}
        empty="No font matches"
        groupToLabel={(group) => group.label ?? null}
        filter={(item, query) => matchesAllTerms(item.label, query)}
        itemToStringLabel={(item) => item.label}
        isItemEqualToValue={(a, b) => a.value === b.value}
        onValueChange={(next) => {
          if (next) onPick(next.value)
        }}
      />
    </div>
  )
}
