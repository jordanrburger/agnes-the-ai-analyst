import { Note } from '../../patterns'
import { EMBEDDINGS_ACTIONS } from './paths'

export function EmbeddingsNote() {
  return (
    <Note tone="neutral" heading="Memory search matches keywords only" actions={EMBEDDINGS_ACTIONS}>
      Embeddings are unavailable: the add-on is missing or its model failed to load. Memory still
      works, but search matches words rather than meaning, and Impact can’t group conversations into
      topics.
    </Note>
  )
}
