### Fixed
- Registering a design system with its first bundle now validates and stores it in one server call, leaving no empty row after a failed write and avoiding client-side deletion of a concurrent version. The CLI remains compatible with older servers using a two-call fallback without automatic deletion.
