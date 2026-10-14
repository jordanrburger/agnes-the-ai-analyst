import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { rawDetail, unwrap } from '../../api/errors'

export type SessionTranscript = components['schemas']['TranscriptResponse']

export function sessionTranscriptApi(api: ApiClient) {
  return {
    get: (username: string, session_file: string): Promise<SessionTranscript> =>
      unwrap(
        api.GET('/api/admin/sessions/{username}/{session_file}/transcript', {
          params: { path: { username, session_file } },
        }),
      ),
  }
}

export function transcriptHint(error: unknown): string | null {
  const detail = rawDetail(error)
  if (!detail || typeof detail !== 'object' || !('hint' in detail)) return null
  const hint = (detail as { hint: unknown }).hint
  return typeof hint === 'string' ? hint : null
}
