import { AppLink, ChatInlineNotice } from '../../patterns'
import type { AdminChangeDoneItem } from './model'

export const AdminChangeDoneRow = ({ item }: { item: AdminChangeDoneItem }) => (
  <ChatInlineNotice tone={item.failed ? 'warn' : 'info'}>
    {item.failed ? 'Could not change with your admin rights' : 'Changed with your admin rights'}
    {item.summary ? `: ${item.summary}` : ''} · <AppLink href="/me/admin-changes">details</AppLink>
  </ChatInlineNotice>
)
