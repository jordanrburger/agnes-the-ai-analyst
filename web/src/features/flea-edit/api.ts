import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type FleaEdit = components['schemas']['FleaEditResponse']

export interface FleaEditSave {
  name: string
  title: string
  tagline: string
  description: string
  category: string
  videoUrl: string
  photo: File | null
  bundle: File | null
}

function saveBody(save: FleaEditSave): FormData {
  const form = new FormData()
  if (save.name) form.append('name', save.name)
  form.append('title', save.title)
  form.append('tagline', save.tagline)
  form.append('description', save.description)
  form.append('category', save.category)
  form.append('video_url', save.videoUrl)
  if (save.bundle) form.append('file', save.bundle)
  if (save.photo) form.append('photo', save.photo)
  return form
}

export function fleaEditApi(api: ApiClient) {
  return {
    get: (entityId: string): Promise<FleaEdit> =>
      unwrap(
        api.GET('/api/marketplace/flea/{entity_id}/edit', {
          params: { path: { entity_id: entityId } },
        }),
      ),
    save: (entityId: string, save: FleaEditSave) =>
      unwrap(
        api.PUT('/api/store/entities/{entity_id}', {
          params: { path: { entity_id: entityId } },
          body: {},
          bodySerializer: () => saveBody(save),
        }),
      ),
  }
}
