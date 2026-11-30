import { DropdownMenu as Base } from '@keboola/design'
import {
  createContext,
  useContext,
  useRef,
  useState,
  type ComponentProps,
  type MouseEvent,
  type PointerEvent,
  type RefObject,
} from 'react'

interface TapState {
  open: boolean
  setOpen: (open: boolean) => void
  mousePressAt: RefObject<number | null>
  touchPointer: RefObject<number | null>
  touchOpenedAt: RefObject<number | null>
}

const TapContext = createContext<TapState | null>(null)

const PRESS_TO_CLICK_MS = 5000

const TAP_TO_CLICK_MS = 1000

const isTouchOrPen = (pointerType: unknown): boolean =>
  pointerType === 'touch' || pointerType === 'pen'

const clickPointerType = (event: MouseEvent): unknown =>
  'pointerType' in event.nativeEvent ? event.nativeEvent.pointerType : undefined

export const clickEndsMousePress = (
  clickType: unknown,
  pressAt: number | null,
  clickAt: number,
): boolean => !isTouchOrPen(clickType) && pressAt !== null && clickAt - pressAt < PRESS_TO_CLICK_MS

export const followsTouchTap = (openedAt: number | null, clickAt: number): boolean =>
  openedAt !== null && clickAt >= openedAt && clickAt - openedAt < TAP_TO_CLICK_MS

const releasedInside = (event: PointerEvent<HTMLElement>): boolean => {
  const box = event.currentTarget.getBoundingClientRect()
  if (box.width === 0 && box.height === 0) return true
  return (
    event.clientX >= box.left &&
    event.clientX <= box.right &&
    event.clientY >= box.top &&
    event.clientY <= box.bottom
  )
}

function Root({
  open: openProp,
  defaultOpen = false,
  onOpenChange,
  ...props
}: ComponentProps<typeof Base>) {
  const [ownOpen, setOwnOpen] = useState(defaultOpen)
  const mousePressAt = useRef<number | null>(null)
  const touchPointer = useRef<number | null>(null)
  const touchOpenedAt = useRef<number | null>(null)
  const open = openProp ?? ownOpen
  const setOpen = (next: boolean) => {
    if (openProp === undefined) setOwnOpen(next)
    onOpenChange?.(next)
  }
  return (
    <TapContext.Provider value={{ open, setOpen, mousePressAt, touchPointer, touchOpenedAt }}>
      <Base {...props} open={open} onOpenChange={setOpen} />
    </TapContext.Provider>
  )
}

function Trigger({
  onPointerDown,
  onPointerUp,
  onPointerCancel,
  onMouseDown,
  onClick,
  ...props
}: ComponentProps<typeof Base.Trigger>) {
  const tap = useContext(TapContext)
  const pressed = (event: PointerEvent<HTMLButtonElement>) => {
    onPointerDown?.(event)
    if (!tap) return
    const touch = isTouchOrPen(event.pointerType)
    tap.mousePressAt.current = event.pointerType === 'mouse' ? event.timeStamp : null
    tap.touchPointer.current = touch && event.button === 0 ? event.pointerId : null
    if (event.pointerType !== 'mouse') event.preventDefault()
  }
  const released = (event: PointerEvent<HTMLButtonElement>) => {
    onPointerUp?.(event)
    if (!tap || tap.touchPointer.current !== event.pointerId) return
    tap.touchPointer.current = null
    if (!releasedInside(event)) return
    tap.touchOpenedAt.current = event.timeStamp
    tap.setOpen(!tap.open)
  }
  const cancelled = (event: PointerEvent<HTMLButtonElement>) => {
    onPointerCancel?.(event)
    if (tap) tap.touchPointer.current = null
  }
  const mousePressed = (event: MouseEvent<HTMLButtonElement>) => {
    onMouseDown?.(event)
    if (tap && followsTouchTap(tap.touchOpenedAt.current, event.timeStamp)) event.preventDefault()
  }
  const clicked = (event: MouseEvent<HTMLButtonElement>) => {
    onClick?.(event)
    if (!tap || event.detail === 0 || event.defaultPrevented) return
    const pressAt = tap.mousePressAt.current
    const tappedAt = tap.touchOpenedAt.current
    tap.mousePressAt.current = null
    tap.touchOpenedAt.current = null
    if (followsTouchTap(tappedAt, event.timeStamp)) return
    if (clickEndsMousePress(clickPointerType(event), pressAt, event.timeStamp)) return
    tap.setOpen(!tap.open)
  }
  return (
    <Base.Trigger
      {...props}
      onPointerDown={pressed}
      onPointerUp={released}
      onPointerCancel={cancelled}
      onMouseDown={mousePressed}
      onClick={clicked}
    />
  )
}

export const DropdownMenu = Object.assign(Root, {
  Trigger,
  Content: Base.Content,
  Group: Base.Group,
  Sub: Base.Sub,
  SubContent: Base.SubContent,
  SubTrigger: Base.SubTrigger,
  Separator: Base.Separator,
  Label: Base.Label,
  Item: Base.Item,
  CheckboxItem: Base.CheckboxItem,
  RadioGroup: Base.RadioGroup,
  RadioItem: Base.RadioItem,
  ItemDescription: Base.ItemDescription,
})
