### Fixed
- **A Private store item no longer freezes for its owner after one blocked
  review.** A skill or plugin kept to its owner used to stop updating, and
  report `installable: false`, once any of its versions failed review, even
  after later versions passed. The verdict on the version actually being
  served now decides: a blocked version is still never served, and the next
  version that passes goes live for the owner and the groups it is shared with,
  also when the version being served was the blocked one. When the served
  version cannot be identified, any blocked version still holds the item back.
- **Overriding or rescanning a Private item keeps it Private.** An admin
  override or rescan used to publish it to everyone. A rescan or retry that
  would put a blocked Private version back in front of its owner while the
  review runs is refused; override it or upload a fixed version instead. A rescan that fails
  the checks on an item shared with everyone now holds it at pending instead of
  marking it hidden, so it no longer reads as Private, and an older approval
  landing afterwards does not publish it again.
- **`agnes store status` says what an approval means for a Private item**, and
  the detail page's install button now honours group shares the way installing
  does.
- **The admin submission page labels an override "Approved by override"**
  (it said "Published by override"); its subtitle says whether the item was
  published or stays private to its owner.
