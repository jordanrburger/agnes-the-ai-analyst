import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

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
