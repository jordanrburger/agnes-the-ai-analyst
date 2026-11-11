import { Button } from '@keboola/design'
import { AppLink } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { EMBED_PROVIDERS, publicLink } from './embedRequest'
import type { EmbedPlayer } from './useEmbedPlayer'

export function EmbedPlayerDialog({ player }: { player: EmbedPlayer }) {
  const { state, play, close } = player
  if (!state) return null
  const info = EMBED_PROVIDERS[state.request.provider]
  const heading = `${info.name} ${info.noun}`
  return (
    <DialogShell
      open
      size="large"
      title={heading}
      body={state.request.title}
      onDismiss={close}
      actions={
        <>
          <AppLink external href={publicLink(state.request)}>
            Open on {info.name}
          </AppLink>
          {state.staged && (
            <Button type="button" variant="primary" onClick={play}>
              Play
            </Button>
          )}
          <Button type="button" variant={state.staged ? 'invisible' : 'primary'} onClick={close}>
            Close
          </Button>
        </>
      }
    >
      {state.staged ? (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          This page asked to play a {info.noun} from {info.name}. Nothing is loaded from {info.name}{' '}
          until you press Play.
        </p>
      ) : (
        <iframe
          key={state.src}
          src={state.src}
          title={`${info.name} player`}
          allow={info.allow}
          allowFullScreen
          referrerPolicy="no-referrer"
          style={{
            width: '100%',
            height: '60dvh',
            border: 0,
            borderRadius: 'var(--ds-radius-md)',
            background: 'var(--ds-surface-sunken)',
          }}
        />
      )}
    </DialogShell>
  )
}
