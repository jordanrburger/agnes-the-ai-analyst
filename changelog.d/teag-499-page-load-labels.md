### Internal

- HTTP metrics label a page's first document load with its page route (`/admin/users`) even when the shell catch-all serves it, so per-page series survive retiring the per-route page handlers (TEAG-499).
