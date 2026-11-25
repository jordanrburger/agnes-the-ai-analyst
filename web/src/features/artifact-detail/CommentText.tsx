import { ProseInline } from '../../patterns/ProseView'
import { hasCommentImages, resolveCommentImages } from './commentImages'

export function CommentText({
  source,
  artifactId,
  threadId,
}: {
  source: string
  artifactId: string
  threadId: string
}) {
  if (!hasCommentImages(source)) return <ProseInline source={source} />
  return (
    <ProseInline source={resolveCommentImages(source, artifactId, threadId)} sameOriginImages />
  )
}
