import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArtifactResult } from './ArtifactResult'
import {
  ARTIFACT,
  CLEAR,
  NOTICE,
  NOTICE_RETIRE,
  asArtifact,
  asNotice,
  idOf,
  type ArtifactDetail,
  type NoticeDetail,
} from './events'
import { Notice } from './Notice'

type Item =
  { kind: 'notice'; notice: NoticeDetail } | { kind: 'artifact'; artifact: ArtifactDetail }

export function TranscriptItemsIsland({ mount }: { mount: HTMLElement }) {
  const [items, setItems] = useState<Item[]>([])
  const [retired, setRetired] = useState<ReadonlySet<string>>(new Set())

  useEffect(() => {
    const onNotice = (e: Event) => {
      const notice = asNotice((e as CustomEvent).detail)
      if (notice) setItems((list) => [...list, { kind: 'notice', notice }])
    }
    const onArtifact = (e: Event) => {
      const artifact = asArtifact((e as CustomEvent).detail)
      if (artifact) setItems((list) => [...list, { kind: 'artifact', artifact }])
    }
    const onRetire = (e: Event) => {
      const id = idOf((e as CustomEvent).detail)
      if (id) setRetired((s) => new Set(s).add(id))
    }
    const onClear = () => {
      setItems([])
      setRetired(new Set())
    }
    document.addEventListener(NOTICE, onNotice)
    document.addEventListener(ARTIFACT, onArtifact)
    document.addEventListener(NOTICE_RETIRE, onRetire)
    document.addEventListener(CLEAR, onClear)
    mount.dataset.ready = '1'
    return () => {
      delete mount.dataset.ready
      document.removeEventListener(NOTICE, onNotice)
      document.removeEventListener(ARTIFACT, onArtifact)
      document.removeEventListener(NOTICE_RETIRE, onRetire)
      document.removeEventListener(CLEAR, onClear)
    }
  }, [mount])

  return (
    <>
      {items.map((item) =>
        item.kind === 'notice'
          ? createPortal(
              <Notice notice={item.notice} retired={retired.has(item.notice.id)} />,
              item.notice.slot,
              item.notice.id,
            )
          : createPortal(
              <ArtifactResult
                artifact={item.artifact.artifact}
                undoable={item.artifact.undoable}
              />,
              item.artifact.slot,
              item.artifact.id,
            ),
      )}
    </>
  )
}
