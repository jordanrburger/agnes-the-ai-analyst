import { Note } from '../../patterns/Note'

export type TokenState =
  | { kind: 'idle'; placeholder: string }
  | { kind: 'pending' }
  | { kind: 'issued' }
  | { kind: 'failed'; message: string }

function message(state: TokenState) {
  switch (state.kind) {
    case 'idle':
      return (
        <Note tone="neutral">
          Your token appears <strong>once</strong>, inside the config below — copy the one for your
          editor before you leave this page. Until you generate it, the config shows{' '}
          <code>{state.placeholder}</code> where it goes. Generating again replaces it.
        </Note>
      )
    case 'pending':
      return <Note tone="neutral">Generating…</Note>
    case 'issued':
      return (
        <Note tone="warn">
          Token issued. Copy your editor's config now — the token won't be shown again.
        </Note>
      )
    case 'failed':
      return (
        <Note tone="warn">
          Could not generate a token: {state.message}. Generate it again; if it keeps failing,
          reload the page.
        </Note>
      )
  }
}

export function TokenStatus({ state }: { state: TokenState }) {
  return (
    <div role="status" aria-live="polite">
      {message(state)}
    </div>
  )
}
