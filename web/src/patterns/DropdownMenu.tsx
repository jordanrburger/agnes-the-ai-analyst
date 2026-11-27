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
}

const TapContext = createContext<TapState | null>(null)

const PRESS_TO_CLICK_MS = 5000

const isTouchOrPen = (pointerType: unknown): boolean =>
  pointerType === 'touch' || pointerType === 'pen'

const clickPointerType = (event: MouseEvent): unknown =>
  'pointerType' in event.nativeEvent ? event.nativeEvent.pointerType : undefined

export const clickEndsMousePress = (
  clickType: unknown,
  pressAt: number | null,
  clickAt: number,
): boolean => !isTouchOrPen(clickType) && pressAt !== null && clickAt - pressAt < PRESS_TO_CLICK_MS

function Root({
  open: openProp,
  defaultOpen = false,
  onOpenChange,
  ...props
}: ComponentProps<typeof Base>) {
  const [ownOpen, setOwnOpen] = useState(defaultOpen)
  const mousePressAt = useRef<number | null>(null)
  const open = openProp ?? ownOpen
  const setOpen = (next: boolean) => {
    if (openProp === undefined) setOwnOpen(next)
    onOpenChange?.(next)
  }
  return (
    <TapContext.Provider value={{ open, setOpen, mousePressAt }}>
      <Base {...props} open={open} onOpenChange={setOpen} />
    </TapContext.Provider>
  )
}

function Trigger({ onPointerDown, onClick, ...props }: ComponentProps<typeof Base.Trigger>) {
  const tap = useContext(TapContext)
  const pressed = (event: PointerEvent<HTMLButtonElement>) => {
    onPointerDown?.(event)
    if (!tap) return
    tap.mousePressAt.current = event.pointerType === 'mouse' ? event.timeStamp : null
    if (event.pointerType !== 'mouse') event.preventDefault()
  }
  const clicked = (event: MouseEvent<HTMLButtonElement>) => {
    onClick?.(event)
    if (!tap || event.detail === 0 || event.defaultPrevented) return
    const pressAt = tap.mousePressAt.current
    tap.mousePressAt.current = null
    if (clickEndsMousePress(clickPointerType(event), pressAt, event.timeStamp)) return
    tap.setOpen(!tap.open)
  }
  return <Base.Trigger {...props} onPointerDown={pressed} onClick={clicked} />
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
