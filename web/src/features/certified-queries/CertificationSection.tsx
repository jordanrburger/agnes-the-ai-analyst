import { useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import type { CertifiedQueriesClient } from './api'
import { CertifyForm } from './CertifyForm'
import { OwnerAdmin } from './OwnerAdmin'
import { RefreshPolicy } from './RefreshPolicy'
import { SavedCertification } from './SavedCertification'
import type { CertifiedQueryDetail } from './types'

export const QUERY_BASE = ['certified-queries'] as const

export interface CertificationSectionProps {
  api: ApiClient
  client: CertifiedQueriesClient
  row: CertifiedQueryDetail
  isAdmin: boolean
  onDirtyChange: (dirty: boolean) => void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function CertificationSection({
  api,
  client,
  row,
  isAdmin,
  onDirtyChange,
  toast,
}: CertificationSectionProps) {
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries({ queryKey: QUERY_BASE })
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <SavedCertification row={row} />
      <RefreshPolicy client={client} row={row} onChanged={refresh} toast={toast} />
      {isAdmin && (
        <OwnerAdmin api={api} client={client} row={row} onChanged={refresh} toast={toast} />
      )}
      {row.capabilities.can_manage && (
        <CertifyForm
          key={row.certification.certification_id ?? 'none'}
          client={client}
          row={row}
          onChanged={refresh}
          onDirtyChange={onDirtyChange}
          toast={toast}
        />
      )}
    </div>
  )
}
