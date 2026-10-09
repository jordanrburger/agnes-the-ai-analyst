import type { ApiClient } from '../../../api/client'
import type { components } from '../../../api/schema'
import { unwrap } from '../../../api/errors'

export type CommentThread = components['schemas']['ArtifactCommentThread']
export type CommentReply = components['schemas']['ArtifactCommentReply']
export type ArtifactDetail = components['schemas']['ArtifactDetail']

export function artifactPanelApi(api: ApiClient) {
  return {
    thread: (artifactId: string, threadId: string): Promise<CommentThread> =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/comments/{thread_id}', {
          params: { path: { artifact_id: artifactId, thread_id: threadId } },
        }),
      ),
    threads: (artifactId: string): Promise<CommentThread[]> =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/comments', {
          params: { path: { artifact_id: artifactId } as never },
        }),
      ).then((out) => out.data),
    reply: (artifactId: string, threadId: string, body: string): Promise<CommentReply> =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/comments/{thread_id}/replies', {
          params: { path: { artifact_id: artifactId, thread_id: threadId } },
          body: { body },
        }),
      ),
    artifact: (artifactId: string): Promise<ArtifactDetail> =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}', {
          params: { path: { artifact_id: artifactId } as never },
        }),
      ),
  }
}
