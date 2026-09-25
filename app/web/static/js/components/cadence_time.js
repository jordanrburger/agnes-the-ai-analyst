/* The reader's own time beside a UTC cadence.
 *
 * Schedules run on UTC (the scheduler evaluates UTC), and the words the server
 * writes for a cadence say so: "Weekdays at 06:00 UTC". Someone in Prague then
 * has to add two hours in their head, every time, on every row. This adds the
 * answer next to the fact — "Weekdays at 06:00 UTC · 08:00 your time" — and
 * says "next day" / "previous day" when the conversion crosses midnight.
 *
 * Display only: nothing stored or sent changes, and a reader already on UTC
 * sees the label untouched. One helper for the Schedules tab and the agent
 * builder, so the two pages cannot word it differently.
 *
 *   window.cadenceLocal("Every day at 07:00 and 19:00 UTC")
 *     -> "Every day at 07:00 and 19:00 UTC · 09:00 and 21:00 your time"
 */
(function () {
  "use strict";

  var TIMES = /((?:\d{2}:\d{2})(?:(?:, | and )\d{2}:\d{2})*) UTC/;

  function local(hhmm) {
    var parts = hhmm.split(":");
    var now = new Date();
    var at = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), +parts[0], +parts[1]));
    var text = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    var shift = at.getDate() - at.getUTCDate();
    if (shift > 1) shift = -1; // month boundary: the 1st local vs the 31st UTC
    if (shift < -1) shift = 1;
    if (shift === 1) text += " next day";
    if (shift === -1) text += " previous day";
    return text;
  }

  function cadenceLocal(label) {
    if (!label || new Date().getTimezoneOffset() === 0) return label;
    var m = TIMES.exec(label);
    if (!m) return label;
    var times = m[1].match(/\d{2}:\d{2}/g) || [];
    if (!times.length) return label;
    var mine = times.map(local);
    var joined = mine.length === 1 ? mine[0] : mine.slice(0, -1).join(", ") + " and " + mine[mine.length - 1];
    return label + " · " + joined + " your time";
  }

  if (typeof window !== "undefined") window.cadenceLocal = cadenceLocal;
})();
