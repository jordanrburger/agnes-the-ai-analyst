import { useState, type ReactNode } from 'react'

type Load = { url: string; state: 'loaded' | 'failed' }

export function OrgChartMark({ avatar, photoUrl }: { avatar?: ReactNode; photoUrl?: string }) {
  const [load, setLoad] = useState<Load | undefined>(undefined)
  const current = load && load.url === photoUrl ? load.state : undefined
  if (!photoUrl || current === 'failed') return <>{avatar}</>
  if (!avatar)
    return (
      <img
        className="org-chart__photo org-chart__photo--solo"
        src={photoUrl}
        alt=""
        loading="lazy"
        draggable={false}
        onError={() => setLoad({ url: photoUrl, state: 'failed' })}
      />
    )
  return (
    <span className="org-chart__mark">
      {avatar}
      <img
        className="org-chart__photo"
        data-loaded={current === 'loaded' ? '' : undefined}
        src={photoUrl}
        alt=""
        loading="lazy"
        draggable={false}
        onLoad={() => setLoad({ url: photoUrl, state: 'loaded' })}
        onError={() => setLoad({ url: photoUrl, state: 'failed' })}
      />
    </span>
  )
}
