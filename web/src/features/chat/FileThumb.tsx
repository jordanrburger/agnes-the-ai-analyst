import { useState } from 'react'
import { ExpandableImage } from '../../patterns/ExpandableImage'
import { KindTile } from '../../patterns/KindTile'
import { kindFor, thumbnailable } from './attachments'
import { rawHref, thumbHref } from './sessionFiles'

const SIZES = {
  row: { width: 32, height: 32, tile: 32 },
  picker: { width: 64, height: 48, tile: 44 },
} as const

const IMAGE_CLASS =
  'tw:shrink-0 tw:rounded-md tw:border tw:border-border tw:object-cover tw:object-top'

export const FileThumb = ({
  chatId,
  path,
  name,
  size = 'row',
  expandable = false,
}: {
  chatId: string | null
  path: string
  name: string
  size?: keyof typeof SIZES
  expandable?: boolean
}) => {
  const [broken, setBroken] = useState(false)
  const box = SIZES[size]
  if (broken || !chatId || !thumbnailable(name))
    return <KindTile kind={kindFor(name, '') === 'data' ? 'data' : 'doc'} size={box.tile} />
  const style = { width: box.width, height: box.height }
  if (expandable)
    return (
      <ExpandableImage
        src={thumbHref(chatId, path)}
        fullSrc={rawHref(chatId, path)}
        alt={name}
        width={box.width}
        height={box.height}
        loading="lazy"
        className={IMAGE_CLASS}
        style={style}
        onError={() => setBroken(true)}
      />
    )
  return (
    <img
      src={thumbHref(chatId, path)}
      alt=""
      width={box.width}
      height={box.height}
      loading="lazy"
      decoding="async"
      className={IMAGE_CLASS}
      style={style}
      onError={() => setBroken(true)}
    />
  )
}
