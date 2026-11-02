import type { Phrase } from './aboutModel'

export function ViaLine({ phrases }: { phrases: Phrase[] }) {
  return (
    <span>
      {phrases.map((phrase, index) =>
        phrase.strong ? (
          <strong key={index}>{phrase.text}</strong>
        ) : (
          <span key={index}>{phrase.text}</span>
        ),
      )}
    </span>
  )
}
