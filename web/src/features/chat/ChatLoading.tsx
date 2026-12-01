import { chatColumn, StateView } from '../../patterns'

export function ChatLoading() {
  return (
    <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-y-auto">
      <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pt-4" style={chatColumn}>
        <StateView state="loading" message="Loading conversation…" />
      </div>
    </div>
  )
}
