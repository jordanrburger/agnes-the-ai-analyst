import { splitMentions, type MentionKind } from './mentions'

export const PersonBody = ({
  text,
  targets,
}: {
  text: string
  targets: ReadonlyMap<string, MentionKind>
}) => (
  <div className="tw:whitespace-pre-wrap tw:break-words">
    {splitMentions(text, targets).map((chunk, index) =>
      chunk.type === 'text' ? (
        <span key={index}>{chunk.text}</span>
      ) : (
        <span
          key={index}
          title={chunk.target === 'agent' ? 'Agent' : 'Person'}
          className={`tw:rounded-md tw:px-1 tw:font-medium ${chunk.target === 'agent' ? 'tw:bg-primary/10 tw:text-primary' : 'tw:bg-muted'}`}
        >
          {`@${chunk.handle}`}
        </span>
      ),
    )}
  </div>
)
