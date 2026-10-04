import { Inspector as LegacyInspector } from './Inspector'
import type { PreviewApi } from './api'
import type { ArtifactRowData, InspectorPresentation } from './types'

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
