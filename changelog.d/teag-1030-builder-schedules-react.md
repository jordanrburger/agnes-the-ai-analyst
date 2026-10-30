### Internal
- The staged React agent builder (`/agents/build`, still served from Jinja) gains
  Schedules (add, edit, cadence editor, skill picker, run now, pause, delete and the
  `?schedule=` / `?new_schedule=1` links), standing instructions, team channels and
  instruction history. `GET` and `POST /api/v1/agents/{slug}/schedules` now declare
  their response shape in the OpenAPI schema.
