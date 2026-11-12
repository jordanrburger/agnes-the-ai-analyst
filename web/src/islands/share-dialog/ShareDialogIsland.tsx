import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ShareDialog } from '../../features/share-dialog/ShareDialog'
import { CLOSED, DECLINES_SEEN, OPEN, SAVED, asOpenDetail, type OpenDetail } from './events'

type Wanted = OpenDetail & { n: number }

const emit = (name: string, detail: Record<string, unknown>) =>
  document.dispatchEvent(new CustomEvent(name, { detail }))

export function ShareDialogIsland({ mount, api }: { mount: HTMLElement; api: ApiClient }) {
  const [wanted, setWanted] = useState<Wanted | null>(null)

  useEffect(() => {
    let n = 0
    const onOpen = (e: Event) => {
      const detail = asOpenDetail((e as CustomEvent).detail)
      if (detail) setWanted({ ...detail, n: (n += 1) })
    }
    document.addEventListener(OPEN, onOpen)
    mount.dataset.ready = '1'
    return () => {
      document.removeEventListener(OPEN, onOpen)
      delete mount.dataset.ready
    }
  }, [mount])

  if (!wanted) return null
  const who = { resourceType: wanted.resourceType, resourceId: wanted.resourceId }
  const close = () => {
    setWanted(null)
    emit(CLOSED, who)
  }
  return (
    <ShareDialog
      key={wanted.n}
      api={api}
      request={wanted}
      onClose={close}
      onDeclinesSeen={() => emit(DECLINES_SEEN, who)}
      onSaved={({ state, queued }) => {
        emit(SAVED, { ...who, state, queued })
        close()
      }}
    />
  )
}
