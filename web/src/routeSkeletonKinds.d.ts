declare module 'virtual:route-skeleton-kinds' {
  const kinds: Record<
    string,
    | 'page'
    | 'index'
    | 'detail'
    | 'detail-wide'
    | 'form'
    | 'prose'
    | 'prose-nav'
    | 'builder'
    | 'settings'
    | 'inbox'
    | 'home'
  >
  export default kinds
}
