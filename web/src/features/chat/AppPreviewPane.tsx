import { Button } from '@keboola/design'
import { ExternalLink } from '@keboola/design/icons'
import { StateView } from '../../patterns'
import { SidePanel } from '../../patterns/SidePanel'
import type { AppPreview } from './useAppPreview'

export const AppPreviewPane = ({ preview }: { preview: AppPreview }) => {
  const { state } = preview
  if (!state) return null
  return (
    <SidePanel
      docked
      open
      onOpenChange={(next) => {
        if (!next) preview.close()
      }}
      title="App preview"
      closeLabel="Close preview"
    >
      <div className="tw:flex tw:h-full tw:min-h-0 tw:flex-col">
        {state.error ? (
          <StateView
            state="empty"
            size="page"
            title="Can't show a preview here"
            message={state.error}
            action={
              state.href ? (
                <div className="tw:flex tw:flex-wrap tw:justify-center tw:gap-2">
                  <Button
                    variant="secondary"
                    onClick={() => preview.open(state.slug, state.href ?? '')}
                  >
                    Try again
                  </Button>
                  <Button
                    variant="primary"
                    onClick={() => window.open(state.href ?? '', '_blank', 'noopener')}
                  >
                    Open in new tab
                    <ExternalLink aria-hidden size={14} />
                  </Button>
                </div>
              ) : undefined
            }
          />
        ) : state.url ? (
          <iframe
            key={state.reload}
            src={state.url}
            title="App preview"
            className="tw:min-h-0 tw:w-full tw:flex-1 tw:rounded-md tw:border tw:border-border"
          />
        ) : (
          <StateView state="loading" message="Setting up your app…" />
        )}
      </div>
    </SidePanel>
  )
}
