import { Button, SearchInput } from '@keboola/design'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useNavigate, useRouteContext } from '@tanstack/react-router'
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { askInChat } from '../../patterns/askHandoff'
import { DialogShell } from '../../patterns/DialogShell'
import { KeyHints, listKeyHints, StateView } from '../../patterns/StateView'
import { leavesShell } from '../../routePattern'
import { messageSearchRefusal, quickSearchApi, quickSearchKeys } from './api'
import {
  agentItems,
  pageItems,
  askItem,
  conversationItems,
  flatItems,
  MESSAGE_DELAY_MS,
  messageItems,
  moveHighlight,
  quickGroups,
  searchesMessages,
  type QuickItem,
} from './model'
import { QuickSearchGroup } from './QuickSearchGroup'
import { QuickSearchRow } from './QuickSearchRow'

export const QUICK_SEARCH_INPUT_ID = 'quick-search-input'

const PLACEHOLDER = 'Search agents, conversations and messages'
const ASK_PLACEHOLDER = 'Ask a question or search agents, conversations and messages'

export const QuickSearchDialog = ({ open, onClose }: { open: boolean; onClose: () => void }) => {
  const { api, bootstrap, embedded } = useRouteContext({ from: '__root__' })
  const navigate = useNavigate()
  const canAsk = bootstrap.nav?.can?.can_chat === true
  const brand = bootstrap.instance.brand_short ?? bootstrap.instance.brand
  const placeholder = canAsk ? ASK_PLACEHOLDER : PLACEHOLDER
  const client = useMemo(() => quickSearchApi(api), [api])
  const listId = useId()
  const input = useRef<HTMLInputElement | null>(null)
  const [query, setQuery] = useState('')
  const [messageQuery, setMessageQuery] = useState('')
  const [highlight, setHighlight] = useState({ query: '', index: 0 })
  const [target, setTarget] = useState<QuickItem | null>(null)

  useEffect(() => {
    const next = query.trim()
    const timer = window.setTimeout(() => setMessageQuery(next), MESSAGE_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [query])

  const sources = useQuery({
    queryKey: quickSearchKeys.sources,
    queryFn: client.sources,
    enabled: open,
    staleTime: 30_000,
  })
  const wantsMessages = searchesMessages(messageQuery)
  const messages = useQuery({
    queryKey: quickSearchKeys.messages(messageQuery),
    queryFn: () => client.messages(messageQuery),
    enabled: open && wantsMessages,
    retry: false,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })

  const [now] = useState(() => new Date())
  const local = useMemo(
    () =>
      sources.data
        ? {
            agents: agentItems(sources.data),
            conversations: conversationItems(sources.data, now),
            pages: pageItems(sources.data),
          }
        : { agents: [], conversations: [], pages: [] },
    [sources.data, now],
  )
  const showMessages = searchesMessages(query)
  const messageRows = useMemo(
    () =>
      showMessages && wantsMessages && messages.data
        ? messageItems(messages.data, messageQuery, sources.data?.conversations ?? [], now)
        : [],
    [showMessages, wantsMessages, messages.data, messageQuery, sources.data, now],
  )
  const ask = canAsk && query.trim() ? askItem(query, brand) : null
  const groups = quickGroups(query, local, messageRows, ask)
  const localGroups = groups.filter((group) => group.kind !== 'message' && group.kind !== 'ask')
  const messageGroup = groups.find((group) => group.kind === 'message')
  const askGroup = groups.find((group) => group.kind === 'ask')
  const items = flatItems(groups)
  const settling = showMessages && (query.trim() !== messageQuery || messages.isFetching)
  const refused = showMessages && wantsMessages && messages.isError
  const active =
    items.length === 0
      ? -1
      : Math.min(highlight.query === query ? highlight.index : 0, items.length - 1)
  const activeItem = active >= 0 ? items[active] : undefined
  const optionId = (item: QuickItem) => `${listId}-${item.key}`

  const go = (href: string) => {
    if (leavesShell(bootstrap.routes, bootstrap.route, href, embedded === true))
      window.location.assign(href)
    else void navigate({ href })
  }

  const choose = (item: QuickItem) => {
    setTarget(item)
    onClose()
  }

  const handOff = (item: QuickItem) => {
    if (item.kind === 'ask') void askInChat(query)
    else go(item.href)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setHighlight({
        query,
        index: moveHighlight(active, event.key === 'ArrowDown' ? 1 : -1, items.length),
      })
    } else if (event.key === 'Enter' && activeItem) {
      event.preventDefault()
      choose(activeItem)
    }
  }

  useEffect(() => {
    if (!activeItem) return
    document.getElementById(optionId(activeItem))?.scrollIntoView({ block: 'nearest' })
  })

  const rows = (list: readonly QuickItem[]) =>
    list.map((item) => (
      <QuickSearchRow
        key={item.key}
        id={optionId(item)}
        item={item}
        selected={item === activeItem}
        onHover={() => item !== activeItem && setHighlight({ query, index: items.indexOf(item) })}
        onChoose={() => choose(item)}
      />
    ))

  const clear = () => {
    setQuery('')
    input.current?.focus()
  }

  const body = () => {
    if (!query.trim())
      return (
        <StateView
          state="empty"
          message={
            canAsk
              ? `Ask ${brand} a question, or type an agent's name or words from a conversation to find it.`
              : "Type an agent's name or words from a conversation to find it."
          }
        />
      )
    const askList = askGroup ? (
      <div id={listId} role="listbox" aria-label="Search results">
        <QuickSearchGroup listId={listId} kind="ask">
          {rows(askGroup.items)}
        </QuickSearchGroup>
      </div>
    ) : null
    if (sources.isPending)
      return (
        <>
          <StateView state="loading" message="Searching agents and conversations" />
          {askList}
        </>
      )
    if (sources.isError)
      return (
        <>
          <StateView
            state="failed"
            message="Couldn't load your agents and conversations."
            action={
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => void sources.refetch()}
              >
                Try again
              </Button>
            }
          />
          {askList}
        </>
      )
    if (items.length === 0 && !settling && !refused)
      return (
        <StateView
          state="nothing_found"
          message={`Nothing matches “${query.trim()}”. Try fewer or other words; messages match whole words.`}
          action={
            <Button type="button" variant="secondary" size="small" onClick={clear}>
              Clear search
            </Button>
          }
        />
      )
    return (
      <div id={listId} role="listbox" aria-label="Search results">
        {localGroups.map((group) => (
          <QuickSearchGroup
            key={group.kind}
            listId={listId}
            kind={group.kind}
            count={group.items.length}
          >
            {rows(group.items)}
          </QuickSearchGroup>
        ))}
        {showMessages && messageGroup ? (
          <QuickSearchGroup listId={listId} kind="message" count={messageGroup.items.length}>
            {rows(messageGroup.items)}
          </QuickSearchGroup>
        ) : null}
        {showMessages && !messageGroup && settling ? (
          <QuickSearchGroup listId={listId} kind="message">
            <StateView state="loading" message="Searching messages" />
          </QuickSearchGroup>
        ) : null}
        {showMessages && !messageGroup && !settling && refused ? (
          <QuickSearchGroup listId={listId} kind="message">
            <StateView state="blocked" message={messageSearchRefusal(messages.error)} />
          </QuickSearchGroup>
        ) : null}
        {askGroup ? (
          <QuickSearchGroup listId={listId} kind="ask">
            {rows(askGroup.items)}
          </QuickSearchGroup>
        ) : null}
      </div>
    )
  }

  return (
    <DialogShell
      open={open}
      title={canAsk ? 'Ask or search' : 'Search'}
      size="large"
      onDismiss={onClose}
      initialFocusId={QUICK_SEARCH_INPUT_ID}
      handOff={target ? () => handOff(target) : null}
      actions={<KeyHints hints={listKeyHints} />}
    >
      <SearchInput
        ref={input}
        id={QUICK_SEARCH_INPUT_ID}
        role="combobox"
        aria-label={placeholder}
        aria-expanded={items.length > 0}
        aria-controls={listId}
        aria-activedescendant={activeItem ? optionId(activeItem) : undefined}
        aria-autocomplete="list"
        placeholder={placeholder}
        autoComplete="off"
        value={query}
        disableDebounce
        allowClear
        onValueChange={setQuery}
        onKeyDown={onKeyDown}
      />
      {body()}
    </DialogShell>
  )
}
