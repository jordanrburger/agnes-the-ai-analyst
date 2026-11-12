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
          <StateView state="failed" message={state.error} />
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
