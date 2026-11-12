import { KindTile } from '../../patterns/KindTile'
import { ListRow } from '../../patterns/ListRow'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns/OverflowMenu'
import { httpHref } from './artifactTarget'
import { rowActivity, rowTitle } from './artifactStrip'
import type { ConversationArtifact } from './model'

export const ConversationArtifactRow = ({
  item,
  onPick,
  onShowBeside,
}: {
  item: ConversationArtifact
  onPick: () => void
  onShowBeside: (() => void) | null
}) => {
  const title = rowTitle(item)
  const href = httpHref(item.url)
  const commentsHref = item.roles.includes('commented') ? httpHref(item.comment_url) : ''
  const items: OverflowMenuItem[] = [
    ...(onShowBeside ? [{ label: 'Show beside chat', onSelect: onShowBeside }] : []),
    ...(commentsHref
      ? [{ label: 'Open comments', href: commentsHref, external: true, onSelect: onPick }]
      : []),
  ]
  const action =
    items.length > 0 ? (
      <OverflowMenu variant="invisible" label={`More actions for ${title}`} items={items} />
    ) : undefined
  const row = {
    title,
    sub: rowActivity(item) || undefined,
    mark: <KindTile kind="page" size={32} />,
    action,
    actionReveal: 'hover' as const,
  }
  return href ? (
    <ListRow
      {...row}
      href={href}
      newTab
      aria-label={`${title}, opens in a new tab`}
      onClick={onPick}
    />
  ) : (
    <ListRow {...row} interactive={false} />
  )
}
