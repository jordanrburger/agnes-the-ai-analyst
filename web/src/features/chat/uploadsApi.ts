import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { formBody } from '../store-upload/api'
import type { UploadKind } from './attachments'

export type UploadResult = components['schemas']['ChatUploadResponse']
export type AttachResult = components['schemas']['AttachUploadResponse']
export type ArtifactPage = components['schemas']['ArtifactListResponse']
export type StoreKind = 'skill' | 'agent' | 'plugin'

export interface TableRequest {
  register: boolean
  tableName: string
}

export interface StoreSave {
  file: File
  kind: StoreKind
  share: boolean
}

export interface StoreSaved {
  id: string
  share: boolean
  stack: 'added' | 'pending' | 'failed' | 'skipped'
}

export const ARTIFACT_PAGE_SIZE = 50

export const uploadsApi = (api: ApiClient) => ({
  upload: (
    file: File,
    uploadName: string,
    kind: UploadKind,
    chatId: string,
    table?: TableRequest,
  ): Promise<UploadResult> => {
    const named = new File([file], uploadName, { type: file.type })
    return unwrap(
      api.POST('/api/chat/uploads', {
        body: { file: '', chat_id: chatId, kind, register_as_table: false },
        bodySerializer: () =>
          formBody({
            file: named,
            kind,
            chat_id: chatId,
            register_as_table: table?.register ? 'true' : undefined,
            table_name: table?.register ? table.tableName.trim() : undefined,
          }),
      }),
    )
  },
  list: () => unwrap(api.GET('/api/chat/uploads')),
  attach: (uploadId: string, chatId: string): Promise<AttachResult> =>
    unwrap(
      api.POST('/api/chat/uploads/{upload_id}/attach', {
        params: { path: { upload_id: uploadId } },
        body: { chat_id: chatId },
      }),
    ),
  artifacts: (query: string): Promise<ArtifactPage> =>
    unwrap(
      api.GET('/api/artifacts', {
        params: {
          query: {
            view: 'all',
            include_trashed: false,
            limit: ARTIFACT_PAGE_SIZE,
            ...(query ? { q: query.slice(0, 200) } : { sort: 'updated' }),
          },
        },
      }),
    ),
  probeArtifacts: async (): Promise<boolean> => {
    const { response } = await api.GET('/api/artifacts', {
      params: { query: { view: 'mine', limit: 1 } },
    })
    return response.ok
  },
  saveToStore: async ({ file, kind, share }: StoreSave, install: boolean): Promise<StoreSaved> => {
    const preview = await unwrap(
      api.POST('/api/store/entities/preview', {
        body: { file: '', type: kind },
        bodySerializer: () => formBody({ file, type: kind }),
      }),
    )
    const name = preview.name ?? ''
    const created = await unwrap(
      api.POST('/api/store/entities', {
        body: { file: '', type: kind, access: '', publisher_kind: '', docs: [] },
        bodySerializer: () =>
          formBody({
            file,
            type: kind,
            name,
            description: preview.description ?? '',
            title: preview.title || name,
            access: share ? 'everyone' : 'private',
          }),
      }),
    )
    if (!install) return { id: created.id, share, stack: 'skipped' }
    try {
      const { response } = await api.POST('/api/store/entities/{entity_id}/install', {
        params: { path: { entity_id: created.id } },
      })
      if (response.ok) return { id: created.id, share, stack: 'added' }
      return { id: created.id, share, stack: response.status === 409 ? 'pending' : 'failed' }
    } catch {
      return { id: created.id, share, stack: 'failed' }
    }
  },
})

export type UploadsApi = ReturnType<typeof uploadsApi>
