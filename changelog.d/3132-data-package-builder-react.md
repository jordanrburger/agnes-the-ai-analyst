### Internal
- **The Data Package builder has a React version, staged behind the current page.**
  `/admin/data-packages/new` and `/admin/data-packages/{package_id}/edit` are
  built on the shared builder layout (conversation beside a live configuration
  form) and stay on the existing page until they are flipped. The edit page's
  path parameter is now named `package_id`, like the package detail page.
