import type { SlashItem } from './slashCommands'

export const SlashCommandRow = ({ item }: { item: SlashItem }) => (
  <span className="tw:flex tw:w-full tw:items-baseline tw:gap-2">
    <span className="tw:font-mono">{`/${item.name}`}</span>
    <span className="tw:ml-auto tw:text-xs tw:text-muted-foreground">
      {item.source === 'builtin' ? 'command' : item.source}
    </span>
  </span>
)
