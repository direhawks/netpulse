## NetPulse 2.6.1

- Fix the English and Danish iPerf3 private address help text so Home Assistant no longer reports UNCLOSED_TAG.
- Add a regression assertion for plain configuration descriptions. No changes to measurement logic, routing, dashboard or stored readings.
- Pause routine Python test-dependency version PRs while retaining security update eligibility and GitHub Actions monitoring.

## NetPulse 2.6.0

- Add iPerf3 Speed Test for direct private VPN/LAN throughput using an on-demand SSH-controlled server, ten seconds and four TCP streams each way.
- Pin the SSH host key, require key-only authentication, verify the existing private route and both binaries on configuration, and bound test/server lifetimes. No changes to VPN, routing or firewall.
- Preserve sensor IDs, dashboard, history, schedule and previous measurement methods. Record receiver throughput, ICMP latency, data and TCP retransmissions; retain the last successful measurement on failures.
- Test real SSH public-key authentication/host-key rejection and bidirectional iPerf3, alongside Home Assistant and dashboard regressions.

## NetPulse 2.5.0

- Add Starlink Speed Test through the local router gRPC API. Validate the existing route without modifying it.
- Schedule native tests in Active and Standby; observe external tests with low-frequency local status queries. Reject old, incomplete, duplicate and timed-out results.
- Show mean throughput from raw router samples and the official Starlink integration's fresh PoP latency when available. Preserve existing entities, dashboard and other backends.

## NetPulse 2.4.1

- Observe completed ASUS speed tests from the router UI, the Home Assistant button or NetPulse and import new readings into existing sensors once.
- Preserve scheduled ASUS tests, manual test behaviour, connection history and dashboard design. Do not trigger a second test when observing a result.
- Validate WAN guards and reject ambiguous external measurements when multiple connections do not have a guard.

## NetPulse 2.4.0

- Add optional Asus Speed Test using the router's Home Assistant button and four sensors, detected automatically.
- Wait up to three minutes for a newer router result and fresh valid readings; retain the previous result on failure or timeout.
- Preserve existing sensor IDs, dashboard configuration, history, schedules and other test methods. Reuse WAN guards; do not claim ASN/VPN verification or invent unsupported ASUS metrics.

## NetPulse 2.3.0

- Run the official LibreSpeed CLI 1.0.15 for all uncapped LibreSpeed measurements on Linux ARM64 and x86-64. The first test requires GitHub release access.
- Keep existing network paths, sensors, schedules, backends and byte limits. Capped entries use the earlier engine until explicitly uncapped.
- Hide unused measurement settings and expose CLI version and method in Test duration.

## NetPulse 2.2.0

- Default new connections to LibreSpeed with three staggered workers, 15 seconds per direction and optional data caps. Uncapped tests can transfer several GB.
- Remove profile, stream and adaptive controls. Preserve existing backends, limits, schedules, entities and VPN checks.
- Select an HTTPS endpoint in Amsterdam or Frankfurt when no custom LibreSpeed server is configured. Reset the choice with the existing reset button.
- Retain Cloudflare and dual-provider comparison as explicit alternatives.

## NetPulse 2.1.0

- Use sequential Cloudflare Speed Test samples and interpolated 90th-percentile rates. Remove the seven-second measurement window.
- Keep existing data caps, routes, entities, schedules and Auto server selection. New connections default to a 169 MB cap per direction.
- Show the active method and budget flags. LibreSpeed retains manual controls and uses a 15-second recommended window.

## NetPulse 2.0.0

- Replace rotating 12-run calibration with in-run concurrency adjustment. Keep existing entities, schedules, routing checks, server choices and manual limits.
- Bound both request counts and payload volume. Stream downloads up to 32 MB per request and publish actual request counts and confirmed bytes.
- Compare both directions in optional Auto server selection and reuse the probes for warm-up. Respect per-service cooldowns.

## NetPulse 1.6.1

- Reduce initial Cloudflare Auto warm-up and calibration from 56 to 16 requests per direction.
- Honor HTTP 429 Retry-After dates and delays across restarts, with a five-minute fallback. Display the local retry time in English or Danish.
- Skip paused services during optional server comparison. Preserve the last successful measurements.

## NetPulse 1.6.0

- Simplify setup with a recommended measurement, grouped controls and English and Danish labels. Preserve existing settings and entity IDs.
- Add bounded parallel transfers, adaptive recovery, per-second download sampling and measurement quality. Flag degraded results on the card.
- Optionally compare Cloudflare with a user-supplied LibreSpeed server. Existing entries keep their server.
- Refresh the editor, English dashboard preview and setup guide.

## NetPulse 1.5.1

- Accept a public IPv4 or dynamic DNS hostname for VPN exit checks. Each run pins one public IPv4 for all three checks.
- Track confirmed payload by second, expose response wait and retry diagnostics, and flag degraded readings. One isolated transport failure may be tolerated with enough confirmed data.
- Keep existing entities, schedules and fixed IPs. No system routes are modified.

## NetPulse 1.5.0

- Private IPv4 ping targets, including routers reachable over a VPN.
- Optional per-connection local source IPv4 binding for TCP and ICMP, expected local next-hop gateway checks and exact public exit IP verification.
- Strict exit-IP checks before, between and after throughput directions; mismatches skip the test and preserve successful readings.
- Existing entries, entity IDs, schedules, readings, learned stream counts and dashboard configuration stay unchanged. No host routing changes.

VPN paths must already be configured on the host/router. See the [integration guide](docs/integration.md#vpn-and-private-ping-targets). Update through HACS and restart Home Assistant.

## NetPulse 1.4.0

- Auto learns independently per connection and direction from regular successful tests. Manual counts stay unchanged.
- Reuse learned counts without repeating calibration traffic. Relearn after three sustained drops.
- See actual stream counts, progress and next choice, or reset calibration per connection without deleting readings.

Update through HACS and restart Home Assistant. Learning starts with the next Auto test.

## NetPulse 1.3.2

- Select download and upload parallelism independently or calibrate either direction with Auto. Existing stream counts are preserved.
- Limit adaptive download blocks and retry oversized Cloudflare downloads at the initial size on HTTP 403. Only successful payload counts.
- Last error returns to OK after success and retains the latest failure in its attributes.

Update through HACS and restart Home Assistant.

## NetPulse 1.3.1

- Show the last failure and current test diagnostics per connection, even with logging disabled. Preserve successful readings.
- Use IPinfo /org with a bounded JSON fallback on the same interface. Keep both ASN checks.
- Cover all three measurement profiles and failure recovery in regression tests.

## NetPulse 1.3.0

- New NetPulse icon in standard and high resolution, bundled for Home Assistant 2026.3 and newer.
- Choose Quick, Normal or Precise and 4, 8, 12 or 16 parallel streams per connection.
- Adapt transfer sizes to measured speed or select fixed blocks. Uploads reuse a 256 KiB buffer.
- Choose Cloudflare or supply an authorized HTTPS LibreSpeed PHP backend.
- See test duration, transferred payload including warm-up, per-direction timing, stream count and test server.
- Existing entries keep their schedules, interfaces, provider checks, data limits and dashboard cards. Defaults are Normal, four streams, adaptive sizing and Cloudflare.

Update through HACS, restart Home Assistant and run a test to populate the new sensors. No routing changes are required.
