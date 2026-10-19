import set from './agnes-icons.json'

export type AgnesIconName = keyof typeof set.icons

interface IconData {
  line: string
  body?: string
  dots?: number[][]
}

export interface AgnesIconProps {
  name: AgnesIconName
  size?: number
  active?: boolean
  className?: string
}

export function AgnesIcon({ name, size, active = false, className }: AgnesIconProps) {
  const icon: IconData = set.icons[name]
  return (
    <svg
      className={['agnes-icon', className].filter(Boolean).join(' ')}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      data-agnes-icon={name}
    >
      {icon.body ? (
        <path
          className="agnes-icon-body"
          d={icon.body}
          fill="currentColor"
          fillOpacity={active ? set.activeFill : 0}
        />
      ) : null}
      <path
        d={icon.line}
        stroke="currentColor"
        strokeWidth={set.stroke}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {(icon.dots ?? []).map(([cx, cy, r], i) => (
        <circle key={i} cx={cx} cy={cy} r={r} fill="currentColor" />
      ))}
    </svg>
  )
}

export const AGNES_ICON_NAMES = Object.keys(set.icons) as AgnesIconName[]
