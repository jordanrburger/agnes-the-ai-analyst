import { splitViews } from './fence'
import { parseView, type ViewBlock, type ViewCell } from './schema'

const cellText = (value: ViewCell | undefined): string =>
  value === null || value === undefined ? '' : String(value)

const blockLines = (block: ViewBlock): string[] => {
  switch (block.type) {
    case 'text':
      return [block.text]
    case 'metrics':
      return block.items.map(
        (item) =>
          `${item.label}: ${item.value}${item.unit ? ` ${item.unit}` : ''}${item.change ? ` (${item.change})` : ''}`,
      )
    case 'chart':
    case 'table': {
      const keys =
        block.type === 'table' ? block.columns.map((c) => c.key) : [block.x, ...block.series]
      const head = block.type === 'table' ? block.columns.map((c) => c.label ?? c.key) : keys
      const rows = (block.type === 'table' ? block.rows : block.data).map((row) =>
        keys.map((key) => cellText(row[key])).join('\t'),
      )
      return [...(block.title ? [block.title] : []), head.join('\t'), ...rows]
    }
    case 'list':
      return block.items.map(
        (item) => `- ${item.title}${item.subtitle ? ` — ${item.subtitle}` : ''}`,
      )
    case 'checklist':
      return block.items.map((item) => `[${item.done ? 'x' : ' '}] ${item.label}`)
    case 'timeline':
      return block.items.map((item) => `${item.when}: ${item.title}`)
    case 'steps':
      return block.items.map((item, index) => `${index + 1}. ${item.title}`)
    case 'progress':
      return block.items.map(
        (item) =>
          `${item.label}: ${item.total ? `${item.value} of ${item.total}` : `${item.value}%`}`,
      )
    case 'compare':
      return block.options.map(
        (option) => `${option.name}${option.summary ? `: ${option.summary}` : ''}`,
      )
    case 'schedule':
      return block.days.flatMap((day) => [
        day.label ?? day.date,
        ...day.items.map((item) => `  ${item.time ? `${item.time} ` : ''}${item.title}`),
      ])
    case 'note':
      return [block.text]
    case 'tabs':
      return block.tabs.flatMap((tab) => [tab.label, ...tab.blocks.flatMap(blockLines)])
    case 'section':
      return [block.title, ...block.blocks.flatMap(blockLines)]
    case 'control':
    case 'actions':
      return []
  }
}

export const viewPlainText = (source: string): string => {
  const parsed = parseView(source)
  if (!parsed) return ''
  const { view } = parsed
  return [view.title ?? '', ...view.blocks.map((block) => blockLines(block).join('\n'))]
    .filter((part) => part.trim())
    .join('\n\n')
}

export const withPlainViews = (markdown: string): string =>
  splitViews(markdown)
    .map((piece) => (piece.kind === 'view' ? `\n${viewPlainText(piece.source)}\n` : piece.text))
    .join('')
