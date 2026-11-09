# additive-sharing

**Status:** accepted

**Rule:** Adding a person or group preserves the existing audience and grants; changing the audience or removing another grant requires a separate explicit choice whose effect is shown before saving.

**Applies to:** sharing editors for artifacts and other resources with direct grants and a broader audience.

**Not for:** an explicitly selected replacement of an access list, administrative policy enforcement, or server-side permission changes outside the editor.

**Why:** Adding a recipient and limiting a document to that recipient are different tasks. A sharing editor must not turn an additive action into a removal of other people's access. The product owner explicitly confirmed this distinction while reviewing the artifact sharing redesign.

**Enforcement:**

- spa: review only. The artifact sharing editor keeps audience selection independent from adding people and groups. Verify an addition under restricted, signed-in and public audiences, and verify that removing a direct role does not imply removing access through another source.
- jinja: review only. Existing sharing forms must preserve their current audience when adding a grant.

**Known gaps:**

- There is no cross-resource guard proving the effect of arbitrary save handlers. Existing generic sharing dialogs and legacy templates require review when changed.
- A group membership may be unavailable to an author. The editor must describe possible retained access without claiming to know that membership.
