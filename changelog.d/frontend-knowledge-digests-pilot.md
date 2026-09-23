### Internal
- The knowledge-digests admin page now has a React twin behind the SPA route list. Nothing is served from it yet — the route still renders the existing Jinja page — so the two can be compared before the flip. The page's CSS moved out of the template into `app/web/static/css/knowledge_digests.css` so both twins render from one stylesheet rather than two copies that drift.
