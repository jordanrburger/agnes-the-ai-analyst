import { useState } from 'react'
import { Note } from '../../patterns/Note'

const KEY = 'agnes:flags-tip-hidden'

function hidden(): boolean {
  try {
    return localStorage.getItem(KEY) === '1'
  } catch {
    return false
  }
}

/** The first time agent flags show up, one line on what they are; gone for good once hidden. */
export function FlagsTip() {
  const [gone, setGone] = useState(hidden)
  if (gone) return null
  return (
    <Note
      tone="neutral"
      dismissLabel="Hide this tip"
      onDismiss={() => {
        try {
          localStorage.setItem(KEY, '1')
        } catch {
          // Private mode: it hides for this visit only.
        }
        setGone(true)
      }}
    >
      Agents are AI assistants that check your numbers, often overnight. When one spots something,
      it shows up here with the agent that found it. Open it to see why, or Show to go to the
      figure.
    </Note>
  )
}
