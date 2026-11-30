import { useEffect, useState } from 'react'
import { ExpandableImage } from '../../patterns/ExpandableImage'
import { KindTile } from '../../patterns/KindTile'
import { kindFor, thumbnailable } from './attachments'
import { rawHref, thumbHref } from './sessionFiles'

const SIZES = {
  row: { width: 32, height: 32, tile: 32 },
  picker: { width: 64, height: 48, tile: 44 },
} as const

const ROUNDS = 2
const RETRY_MS = 4000

const IMAGE_CLASS = 'tw:shrink-0 tw:rounded-md tw:border tw:border-border tw:object-cover'

const withQuery = (href: string, version: string | undefined, round: number) =>
  `${href}${version ? `&v=${encodeURIComponent(version)}` : ''}${round > 0 ? `&retry=${round}` : ''}`

export const FileThumb = ({
  chatIds,
  path,
  name,
  version,
  size = 'row',
  expandable = false,
}: {
  chatIds: readonly string[]
  path: string
  name: string
  version?: string
  size?: keyof typeof SIZES
  expandable?: boolean
}) => {
  const [attempt, setAttempt] = useState(0)
  const [waiting, setWaiting] = useState(false)
  useEffect(() => {
    if (!waiting) return
    const timer = window.setTimeout(() => {
      setWaiting(false)
      setAttempt((current) => current + 1)
    }, RETRY_MS)
    return () => window.clearTimeout(timer)
  }, [waiting])
  const box = SIZES[size]
  const attempts = chatIds.length * ROUNDS
  const chat = attempt < attempts ? chatIds[attempt % chatIds.length] : undefined
  if (waiting || !chat || !thumbnailable(name))
    return <KindTile kind={kindFor(name, '') === 'data' ? 'data' : 'doc'} size={box.tile} />
  const round = Math.floor(attempt / chatIds.length)
  const failed = () => {
    const next = attempt + 1
    if (next < attempts && next % chatIds.length === 0) setWaiting(true)
    else setAttempt(next)
  }
  const src = withQuery(thumbHref(chat, path), version, round)
  const style = { width: box.width, height: box.height, objectPosition: 'top' }
  if (expandable)
    return (
      <ExpandableImage
        src={src}
        fullSrc={withQuery(rawHref(chat, path), version, 0)}
        alt={name}
        width={box.width}
        height={box.height}
        loading="lazy"
        className={IMAGE_CLASS}
        style={style}
        onError={failed}
      />
    )
  return (
    <img
      src={src}
      alt=""
      width={box.width}
      height={box.height}
      loading="lazy"
      decoding="async"
      className={IMAGE_CLASS}
      style={style}
      onError={failed}
    />
  )
}
