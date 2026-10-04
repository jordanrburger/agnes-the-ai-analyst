import type { Ref } from 'react'
import { ArtifactRow as LegacyRow } from './ArtifactRow'
import { Inspector as LegacyInspector } from './Inspector'
import type { PreviewApi } from './api'
import { SPACE, T, TYPE, rowColumns, type ColumnsMode } from './styles'
import type { ArtifactRowData, InspectorPresentation, RowActions } from './types'

interface RowProps {
  row: ArtifactRowData
  columns: ColumnsMode
  selected: boolean
  currentUserId: string | null
  actions: RowActions
  rowRef?: Ref<HTMLElement>
}

export function ArtifactRow({ row, columns, selected, currentUserId, actions }: RowProps) {
  return (
    <LegacyRow
      row={row}
      currentUserId={currentUserId}
      selected={selected}
      onSelect={actions.onSelect}
      onTopic={actions.onTopic}
      onWatch={actions.onWatch}
      onCopyLink={actions.onCopyLink}
      compact={columns === 'compact'}
    />
  )
}

export function ListHeader({ columns }: { columns: ColumnsMode }) {
  return (
    <div
      aria-hidden="true"
      style={{
        ...rowColumns(columns),
        ...TYPE.sectionLabel,
        padding: `${SPACE.sm}px ${SPACE.lg}px`,
        borderBottom: `1px solid ${T.borderLight}`,
      }}
    >
      <span>NAME</span>
      {columns === 'full' && <span>OWNER</span>}
      {columns === 'full' && <span>ACCESS</span>}
      <span>EDITED</span>
    </div>
  )
}

interface InspectorProps {
  id: string
  row?: ArtifactRowData
  api: PreviewApi
  currentUserId: string | null
  presentation: InspectorPresentation
  onClose: () => void
  onWatch: (row: ArtifactRowData) => void
  onCopyLink: (row: ArtifactRowData) => void
  onChanged: () => void
  needsChannel?: boolean
}

export function Inspector({ api, onChanged, presentation, ...rest }: InspectorProps) {
  void presentation
  return (
    <LegacyInspector
      {...rest}
      api={api}
      onTag={(id, body) => {
        void api.setTags(id, body).then(onChanged)
      }}
    />
  )
}
