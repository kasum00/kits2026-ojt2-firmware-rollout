# 2. Architecture overview

Owner: **Vũ Thu Huyền** · Slide 5 (the push/pull reasoning is detailed by Lâm in [06_device_checkin_push_pull.md](06_device_checkin_push_pull.md))

![Component diagram](../diagrams/png/08_Component_diagram.png)

## Components
| Component | Role |
|---|---|
| Admin Web / Admin API | Used by Developer, QA, Operator, Admin. JWT authentication |
| Device API | The two endpoints devices call (check-in, report result). mTLS, per-device certificate |
| Campaign Engine / Scheduler | Selects devices per wave, evaluates the wave gate, scans deadlines every minute, auto-pauses |
| PostgreSQL | Source of truth. Transactions, partial unique index (one lock per device), composite foreign keys |
| Object storage + CDN | Stores the ~50 MB images; devices download with a 15-minute signed URL |
| Outbox + queue | Events are written in the same transaction as the state change; a relay publishes them, so none are lost |
| Notifications | Dashboard, e-mail/Slack alerts to the Operator |

UML notation in the diagram: a ball is a provided interface, a socket a required interface; the Admin API controls the Engine through `ICampaignControl`; the dashed «push» arrow is only a "check in now" hint for switches and carries no data.

## Key technology choices
- **PostgreSQL**: the invariants (one locked task per device, four-eyes, firmware must match the device model) are enforced by the database, so they hold even with several processes running.
- **Object storage + CDN**: download egress is the first bottleneck (500 × 10 Mbps = 5 Gbps), so files never go through the API servers.
- **Outbox pattern**: if the server dies between "write DB" and "publish to queue", the event survives; consumers deduplicate.
- **Two separate APIs**: identities differ (people with JWT vs machines with mTLS) and traffic differs (a steady 333 req/s from devices vs a few user actions).

## Trade-offs
- Pull adds up to 5 minutes of latency; reduced with `nextCheckInSeconds = 60` while a device is in a campaign.
- Two APIs to operate instead of one.
- The LLM feature only advises and sits outside the critical path.
