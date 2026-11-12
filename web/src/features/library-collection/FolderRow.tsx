import { Folder } from '@keboola/design/icons'
import { ListRow } from '../../patterns'
import type { CollectionSubfolder } from './types'
import { filesCount } from './words'

export interface FolderRowProps {
  folder: CollectionSubfolder
  href: string
}

export const FolderRow = ({ folder, href }: FolderRowProps) => (
  <ListRow
    href={href}
    mark={<Folder aria-hidden size={16} />}
    title={folder.name}
    clamp={1}
    meta={filesCount(folder.files)}
  />
)
