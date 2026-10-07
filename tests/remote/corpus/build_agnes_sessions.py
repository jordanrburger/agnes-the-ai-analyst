import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent / "agnes" / "sessions"
NS = uuid.UUID("8b1f5a52-3c1e-4c55-9d0e-4b7a1c2d9e10")
MODEL = "claude-sonnet-4-5-20250929"


class Session:
    def __init__(self, name, start, cwd):
        self.name = name
        self.sid = str(uuid.uuid5(NS, name))
        self.t = start
        self.cwd = cwd
        self.n = 0
        self.parent = None
        self.lines = []
        self.tool_n = 0

    def _uuid(self):
        self.n += 1
        return str(uuid.uuid5(NS, f"{self.name}/{self.n}"))

    def _ts(self, seconds):
        self.t += timedelta(seconds=seconds)
        return self.t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{self.t.microsecond // 1000:03d}Z"

    def _base(self, typ, seconds):
        u = self._uuid()
        rec = {
            "parentUuid": self.parent,
            "isSidechain": False,
            "userType": "external",
            "cwd": self.cwd,
            "sessionId": self.sid,
            "version": "2.1.14",
            "gitBranch": "main",
            "type": typ,
            "uuid": u,
            "timestamp": self._ts(seconds),
        }
        self.parent = u
        return rec

    def snapshot(self):
        self.lines.append(
            {
                "type": "file-history-snapshot",
                "messageId": str(uuid.uuid5(NS, f"{self.name}/snapshot")),
                "snapshot": {"trackedFileBackups": {}, "timestamp": self._ts(0)},
                "isSnapshotUpdate": False,
            }
        )

    def user(self, text, seconds=20):
        rec = self._base("user", seconds)
        rec["message"] = {"role": "user", "content": text}
        self.lines.append(rec)

    def assistant(self, blocks, seconds=6, stop="end_turn", tokens=(1200, 180)):
        rec = self._base("assistant", seconds)
        content = []
        ids = []
        for b in blocks:
            if isinstance(b, str):
                content.append({"type": "text", "text": b})
            else:
                name, inp = b
                self.tool_n += 1
                tid = "toolu_" + uuid.uuid5(NS, f"{self.name}/tool/{self.tool_n}").hex[:24]
                ids.append(tid)
                content.append({"type": "tool_use", "id": tid, "name": name, "input": inp})
        rec["message"] = {
            "id": "msg_" + uuid.uuid5(NS, f"{self.name}/msg/{self.n}").hex[:24],
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "content": content,
            "stop_reason": "tool_use" if ids else stop,
            "stop_sequence": None,
            "usage": {
                "input_tokens": tokens[0],
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": tokens[0] * 6,
                "output_tokens": tokens[1],
            },
        }
        rec["requestId"] = "req_" + uuid.uuid5(NS, f"{self.name}/req/{self.n}").hex[:24]
        self.lines.append(rec)
        return ids

    def result(self, tool_id, output, is_error=False, seconds=3):
        rec = self._base("user", seconds)
        rec["message"] = {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": output, "is_error": is_error}],
        }
        rec["toolUseResult"] = {
            "stdout": "" if is_error else output,
            "stderr": output if is_error else "",
            "interrupted": False,
        }
        self.lines.append(rec)

    def write(self):
        path = OUT / f"{self.name}.jsonl"
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self.lines), encoding="utf-8")


def s1():
    s = Session(
        "net-revenue-by-channel", datetime(2026, 2, 24, 8, 58, 11, 120000, tzinfo=UTC), "/home/analyst/northwind"
    )
    s.snapshot()
    s.user(
        "What was Northwind Outfitters net revenue by order channel over the last 12 months? Use our metric definition."
    )
    (t0,) = s.assistant([("Skill", {"skill": "northwind-revenue-check"})], tokens=(1100, 25))
    s.result(t0, "Launching skill: northwind-revenue-check")
    (t1,) = s.assistant(
        [
            "I'll look up the net revenue metric definition first so the numbers match the catalog.",
            (
                "Bash",
                {
                    "command": "agnes catalog --metrics --show revenue/net_revenue",
                    "description": "Show the net revenue metric",
                },
            ),
        ]
    )
    s.result(
        t1,
        "revenue/net_revenue  Net Revenue (EUR)\nsql: SELECT ROUND(SUM(total_amount), 2) AS net_revenue FROM orders WHERE status NOT IN ('cancelled', 'returned')\nvariants: by_month, by_channel",
    )
    (t2,) = s.assistant(
        [
            (
                "Bash",
                {
                    "command": "agnes query \"SELECT channel, ROUND(SUM(total_amount), 2) AS net_revenue FROM orders WHERE status NOT IN ('cancelled', 'returned') GROUP BY 1 ORDER BY 2 DESC\"",
                    "description": "Net revenue by channel",
                },
            )
        ],
        tokens=(1500, 120),
    )
    s.result(
        t2,
        "channel     net_revenue\nweb         991404.12\nmobile_app  627882.40\nphone        94321.55\napi          86632.61\n(4 rows)",
    )
    s.assistant(
        [
            "Net revenue over the last 12 months, excluding cancelled and returned orders:\n\n| Channel | Net revenue (EUR) |\n|---|---|\n| web | 991,404.12 |\n| mobile_app | 627,882.40 |\n| phone | 94,321.55 |\n| api | 86,632.61 |\n\nThe web shop brings a bit over half of net revenue and the mobile app about a third."
        ],
        seconds=8,
        tokens=(1800, 260),
    )
    s.user(
        "Good. Remember for next time: the finance team wants channel splits rounded to whole euros. Tag it AGNX-5201.",
        seconds=45,
    )
    s.assistant(
        ["Noted: channel splits for finance are rounded to whole euros (AGNX-5201). I'll apply that from now on."],
        tokens=(1900, 60),
    )
    s.user("Now the same split for January 2026 only, rounded that way.", seconds=30)
    (t3,) = s.assistant(
        [
            (
                "Bash",
                {
                    "command": "agnes query \"SELECT channel, ROUND(SUM(total_amount)) AS net_revenue FROM orders WHERE status NOT IN ('cancelled', 'returned') AND created_at >= DATE '2026-01-01' AND created_at < DATE '2026-02-01' GROUP BY 1 ORDER BY 2 DESC\"",
                    "description": "January 2026 net revenue by channel",
                },
            )
        ],
        tokens=(2000, 140),
    )
    s.result(
        t3,
        "channel     net_revenue\nweb         118204\nmobile_app   74611\nphone        11290\napi          10007\n(4 rows)",
    )
    s.assistant(
        [
            "January 2026 net revenue by channel, rounded to whole euros: web 118,204, mobile_app 74,611, phone 11,290, api 10,007 EUR."
        ],
        tokens=(2100, 90),
    )
    s.write()


def s2():
    s = Session(
        "support-sla-investigation", datetime(2026, 2, 25, 13, 4, 40, 500000, tzinfo=UTC), "/home/analyst/northwind"
    )
    s.snapshot()
    s.user("Are critical support tickets meeting the 4 hour first-response target? Check the support_tickets table.")
    (t1,) = s.assistant(
        [
            "Let me compute first-response hours for critical tickets.",
            (
                "Bash",
                {
                    "command": "agnes query \"SELECT COUNT(*) AS tickets, AVG(date_diff('minute', created_at, first_reply_at) / 60.0) AS avg_hours FROM support_tickets WHERE priority = 'critical'\"",
                    "description": "Average first response for critical tickets",
                },
            ),
        ]
    )
    s.result(
        t1,
        'Error: Binder Error: Referenced column "first_reply_at" not found in FROM clause!\nCandidate bindings: "first_response_at", "resolved_at", "created_at"',
        is_error=True,
    )
    (t2,) = s.assistant(
        [
            "The column is called first_response_at, not first_reply_at. Retrying with the right name.",
            (
                "Bash",
                {
                    "command": "agnes query \"SELECT COUNT(*) AS tickets, ROUND(MEDIAN(date_diff('minute', created_at, first_response_at) / 60.0), 2) AS median_hours, COUNT(*) FILTER (WHERE date_diff('minute', created_at, first_response_at) > 240) AS over_target FROM support_tickets WHERE priority = 'critical' AND first_response_at IS NOT NULL\"",
                    "description": "Median first response for critical tickets",
                },
            ),
        ],
        tokens=(1600, 150),
    )
    s.result(t2, "tickets  median_hours  over_target\n31       2.95          9\n(1 row)")
    (t3,) = s.assistant(
        [
            ("mcp__agnes__knowledge_search", {"query": "critical ticket first response target", "k": 3}),
        ],
        tokens=(1700, 40),
    )
    s.result(
        t3,
        "[1] Critical ticket response target (memory, support): Critical support tickets must receive a first response within 4 hours, around the clock.\n[2] Waiting on customer pauses the clock (memory, support)",
    )
    s.assistant(
        [
            "Critical tickets mostly meet the target: the median first response is 2.95 hours, but 9 of 31 answered critical tickets (29 percent) took longer than 4 hours. Corporate memory confirms the target is 4 hours around the clock, so weekend coverage is the likely gap."
        ],
        seconds=9,
        tokens=(2000, 210),
    )
    s.user("Put the weekend coverage finding in our notes with code AGNX-5202 and stop there.", seconds=50)
    s.assistant(
        ["Recorded: weekend coverage causes most critical-ticket misses of the 4 hour target (AGNX-5202)."],
        tokens=(2100, 50),
    )
    s.write()


def s3():
    s = Session(
        "campaign-ctr-deep-dive", datetime(2026, 2, 26, 15, 30, 2, 250000, tzinfo=UTC), "/home/analyst/northwind"
    )
    s.snapshot()
    s.user("<command-name>/weekly-kpis</command-name>\n<command-args>2026-02-23</command-args>")
    (t1,) = s.assistant(
        [
            "I'll gather the weekly numbers with a research subagent and then write the summary.",
            (
                "Task",
                {
                    "description": "Collect weekly KPI numbers",
                    "subagent_type": "general-purpose",
                    "prompt": "Query net revenue, AOV, lead conversion, bounce rate, resolution rate and CSAT for Northwind Outfitters for the week starting 2026-02-23 and the week before.",
                },
            ),
        ],
        tokens=(1400, 160),
    )
    s.result(
        t1,
        "Week 2026-02-23 vs previous: net revenue 41,210 EUR (+3.1 %), AOV 1,021 EUR (-0.8 %), lead conversion 17.9 % (+0.6 pp), bounce 34.1 % (-0.4 pp), resolution 76.0 % (+1.2 pp), CSAT 3.91 (+0.05).",
        seconds=40,
    )
    (t2,) = s.assistant(
        [
            ("Read", {"file_path": "/home/analyst/northwind/reports/kpi-template.md"}),
        ],
        tokens=(1600, 30),
    )
    s.result(t2, "# Weekly KPIs - {{week}}\n\n| KPI | Value | Change |\n|---|---|---|\n{{rows}}\n\nKPI digest {{code}}")
    (t3,) = s.assistant(
        [
            (
                "Write",
                {
                    "file_path": "/home/analyst/northwind/reports/weekly-kpis-2026-02-23.md",
                    "content": "# Weekly KPIs - 2026-02-23\n\n| KPI | Value | Change |\n|---|---|---|\n| Net revenue | 41,210 EUR | +3.1 % |\n| AOV | 1,021 EUR | -0.8 % |\n| Lead conversion | 17.9 % | +0.6 pp |\n| Bounce rate | 34.1 % | -0.4 pp |\n| Resolution rate | 76.0 % | +1.2 pp |\n| CSAT | 3.91 | +0.05 |\n\nKPI digest AGNX-7302",
                },
            ),
        ],
        tokens=(1800, 240),
    )
    s.result(t3, "File created successfully at: /home/analyst/northwind/reports/weekly-kpis-2026-02-23.md")
    s.assistant(
        [
            "The weekly KPI summary is in reports/weekly-kpis-2026-02-23.md. Net revenue grew 3.1 percent and CSAT improved to 3.91."
        ],
        tokens=(1900, 70),
    )
    s.user("Why did click-through rate on paid social drop? Dig into campaigns.", seconds=60)
    (t4,) = s.assistant(
        [
            (
                "Bash",
                {
                    "command": 'agnes query "SELECT channel, SUM(impressions) AS impressions, SUM(clicks) AS clicks, ROUND(SUM(clicks) / SUM(impressions), 4) AS ctr FROM campaigns GROUP BY 1 ORDER BY ctr"',
                    "description": "Click-through rate by campaign channel",
                },
            )
        ],
        tokens=(2000, 130),
    )
    s.result(
        t4,
        "channel         impressions  clicks  ctr\ndisplay         1204330      21442   0.0178\npaid_social      988410      31240   0.0316\nretargeting      402118      24890   0.0619\nemail            310220      27404   0.0883\n(4 rows)",
    )
    s.assistant(
        [
            "Paid social click-through is 3.16 percent, below email and retargeting but above display. The drop comes from the Brand Awareness campaign, which added impressions without clicks. The Kestrel recommendation is to cap brand awareness impressions at 20 percent of the paid social budget, reference AGNX-5203."
        ],
        seconds=10,
        tokens=(2300, 230),
    )
    s.write()


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    s1()
    s2()
    s3()
