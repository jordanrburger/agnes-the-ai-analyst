import { Fragment } from 'react'

const ENTITIES: Record<string, string> = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#x27;': "'",
  '&#39;': "'",
}

function decode(text: string): string {
  return text.replace(/&(?:amp|lt|gt|quot|#x27|#39);/g, (m) => ENTITIES[m] ?? m)
}

export function Snippet({ html }: { html: string }) {
  const parts = html.split(/(<mark>.*?<\/mark>)/s)
  return (
    <>
      {parts.map((part, i) => {
        const hit = /^<mark>(.*)<\/mark>$/s.exec(part)
        return hit ? (
          <mark key={i}>{decode(hit[1] ?? '')}</mark>
        ) : (
          <Fragment key={i}>{decode(part)}</Fragment>
        )
      })}
    </>
  )
}
