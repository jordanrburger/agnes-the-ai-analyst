import { sameOriginImageRenderer } from '../../patterns/markdown'
import { ProseInline } from '../../patterns/ProseView'
import { commentImageUrl, splitCommentImages } from './commentImages'

export function CommentText({
  source,
  artifactId,
  threadId,
}: {
  source: string
  artifactId: string
  threadId: string
}) {
  const parts = splitCommentImages(source)
  if (!parts.some((part) => 'sha256' in part)) return <ProseInline source={source} />
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {parts.map((part, index) =>
        'sha256' in part ? (
          <span key={index} className="tw:block tw:*:h-auto tw:*:max-w-full">
            {sameOriginImageRenderer({
              src: commentImageUrl(artifactId, threadId, part.sha256),
              alt: part.alt,
            })}
          </span>
        ) : part.text.trim() ? (
          <ProseInline key={index} source={part.text} />
        ) : null,
      )}
    </div>
  )
}
