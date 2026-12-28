# NetPulse

Scheduled, interface-bound internet measurements for Home Assistant on Linux. Each connection has its own device, 15 sensors and two buttons. No router switching or route changes.

## Install

In HACS add https://github.com/direhawks/netpulse as a custom repository of type Integration. Download NetPulse and restart Home Assistant (2025.12 or later). Alternatively extract the release asset netpulse.zip directly into config/custom_components/netpulse/ and restart.

1. Open Settings → Devices & services → Add integration → NetPulse. Add one entry for each connection.
2. Choose a unique name and an interface visible to Home Assistant Core. Use ASN 0 to detect and confirm the provider on this path. Check its name before accepting. A known ASN can be entered offline.
3. Choose local start time and interval. The default is once daily at 03:00. Choose 1, 2, 3, 4, 6, 8, 12 or 24 hours. For example 03:15 every six hours runs at 03:15, 09:15, 15:15 and 21:15. Simultaneous tests queue. Missed slots while HA is down are skipped. Disable scheduling for manual tests only.
4. Optionally require an entity and its exact raw state, for example a primary WAN status sensor. Optionally select a notification script accepting title and message.
5. Press the device test button and check status and provider. Use Configure to edit the connection later. Set ASN to 0 again when changing provider. Changing path, guard or ping target clears the previous result. Changing the schedule preserves it.

## Network requirements

Use Linux with SO_BINDTODEVICE support and an IPv4 internet route for each selected interface. DNS uses the system resolver. Two WAN ports behind one router do not automatically provide two selectable paths. A provider check cannot distinguish two lines on the same ASN. Use a WAN state guard for failover routers.

For a separate standby Wi-Fi connection, a route only to the antenna management address is insufficient. From the host shell, check the following, substituting your actual Wi-Fi interface.

~~~sh
ip route get 1.1.1.1
ip route get 1.1.1.1 oif wlan0
~~~

The first should still use the primary router. The second needs the standby gateway via Wi-Fi. If missing, configure a separate policy routing table with the standby gateway and an output-interface rule for bound traffic on the host. Keep the primary default route intact. Verify both lookups again and confirm ASN detection. A shell inside an add-on may show container routes instead.

## VPN and private ping targets

Add another NetPulse entry; do not edit the existing WAN entries. A private ping target (RFC 1918 or shared CGNAT space) measures latency to that address, not the public internet. Download/upload still use the chosen internet test server.

- **Network interface** selects an interface visible to Home Assistant Core, for example an existing tunnel interface.
- **Local source IP** optionally binds every TCP and ICMP socket to an IPv4 address already assigned to the HA host. Use this with an existing source-based routing rule on the host or router; do not enter the remote router IP here.
- **Expected local gateway** optionally checks the next hop reported by Linux for resolved HTTPS destinations. It requires the `ip` command in the HA Core environment and an expected public IP. Leave blank for point-to-point tunnels, or if the remote router is not the HA host's actual next hop. It does not create or select a route by itself.
- **Expected public IPv4 or dynamic DNS hostname** accepts a public IPv4 or a bare hostname such as `vpn.example.org`. Use a DNS-only record pointing to the exit, without a scheme, port or path. The system resolver must return one distinct public IPv4. Each run pins that address for the duration of the checks. Missing, private or ambiguous answers skip the test and retain previous readings. DNS caches can delay detection after a change. With this enabled, IPinfo JSON verifies the exact public IP and ASN using a fresh bound connection before download, before upload and after the test. A mismatch skips the sample. A lookup failure also prevents a new result. An IP change during a run can skip that measurement. This setting does not update WireGuard endpoints or routes.

For a separate site-to-site VPN, the remote router's private LAN address may be used as the ping target. To measure that site's internet, the VPN must also route internet traffic for the chosen interface or local source IP through the remote site's WAN. A tunnel that only carries remote LAN traffic cannot provide a remote internet speed test. If the VPN is on an upstream router rather than HA, configure that router's policy routing for a dedicated source address; NetPulse does not override the router's policy.

Gateway checks are read-only and use the host route to resolved destinations; public-IP checks sample the exit at key points, not continuously. For strict prevention of any traffic using the wrong WAN during a transient outage, configure a fail-closed routing/firewall policy (VPN kill switch) on the host/router. DNS still uses the system resolver. No global routes are changed, and existing entries need no configuration changes.

## HomePulse

[DUO example](../examples/homepulse.json) uses placeholder entity IDs. Pick the actual sensors under each device. Keep your existing primary status, icons and colors. Enable show_secondary and show_secondary2 on the group. Add these fields to each button, replacing the IDs.

~~~yaml
secondary_entity: sensor.fiber_speed
secondary2_entity: sensor.fiber_test_details
~~~

Speed shows download and upload. Test details includes time and latency with a warning after failed or skipped attempts. Individual sensors expose download, upload, ping, jitter, loss, last successful test, status and provider.

## Profiles

### Cloudflare

NetPulse implements the throughput method used by [Cloudflare Speed Test for Home Assistant](https://github.com/DigitallyRefined/ha-cloudflare-speed-test) and [cloudflarepycli v2.1.6-rc](https://github.com/DigitallyRefined/cloudflarepycli/tree/v2.1.6-rc) on the existing route-bound HTTP session. No separate CLI or dependency is required.

1. Measure 20 one-byte latency samples. HTTP latency and jitter are separate attributes. The existing ping, loss and jitter sensors keep their configured ICMP target.
2. Download 100 kB × 10, 1 MB × 8, 10 MB × 6 and 25 MB × 4 sequentially.
3. Upload 100 kB × 8, 1 MB × 6 and 10 MB × 4 sequentially.

Download subtracts server processing time. Upload uses server time when positive, otherwise elapsed time. NetPulse validates the accepted byte count if present and rejects incomplete responses or unusable timing headers. It interpolates the 90th percentile of per-request bit rates separately in each direction. These rates are different from aggregate parallel throughput. Expect a possible step in historical charts after upgrading.

The full sequence takes 66 requests and 215.8 MB plus 20 bytes, excluding route checks and optional server selection. Existing per-direction caps still apply. Only whole samples fit. A cap below 169 MB shortens download and one below 46.8 MB shortens upload. Check method, quality (complete or short), download_budget_limited and upload_budget_limited. No fixed measurement window applies. A 30-second connection timeout, 300-second idle read timeout and 40-minute overall safeguard bound stalled runs.

### LibreSpeed

Saved profile and stream controls apply when LibreSpeed is selected. Quick, Recommended and Precise schedule transfers for 3, 15 and 30 seconds per direction respectively, subject to the request and data limits. Outstanding transfers have a short drain period.

### Learning in Auto

Auto begins with two connections. After successful transfers it can use four. A clean result below 30 Mbit/s limits the next run to two connections in that direction. Reset calibration clears this hint. Old rotation samples are discarded on upgrade. Manual settings still override the stream limit.

A fixed server uses two warm-up requests per direction. Auto server comparison uses the selection probes as warm-up when both candidates are eligible. With adaptive sizing, the measurement stops scheduling after 24 requests per direction, even if the data budget is larger. Fixed blocks are limited to 48 requests. Adaptive blocks grow up to 32 MB for downloads and 2 MB for uploads.

In **Test duration**, check **test_requests** for all speed-test requests, including selection and warm-up. Provider lookups and ICMP are separate. Directional request counts cover the measured phase. The request limit flag indicates unused payload budget when the request ceiling was reached. On failure, **Last error** includes started measurement requests and fully confirmed payload bytes where available.

For LibreSpeed supply the HTTPS directory containing garbage.php and empty.php, for example `https://your-server.example/backend`. Only use a server you control or have permission to test. No credentials, query strings or redirects. Allow POST requests up to 2 MB. LibreSpeed downloads use whole MiB blocks, so a small budget can reduce the number of active streams. Its download warm-up uses one MiB per warmed stream, up to two streams. IPinfo still checks the public provider before and after the test.

**Test duration** measures elapsed seconds including provider checks, ping and warm-up, excluding queue time. **Test data used** counts completed download and upload test payload in decimal MB, including warm-up. It excludes transport overhead, replies to uploads, ping, provider lookups and failed attempts. It is not a billing counter. Attributes include raw bytes, seconds per direction, stream counts, server and profile. Values refer to the last successful run.

## Measurement and privacy

HTTPS transfers to the selected server estimate application throughput including protocol delays and local Wi-Fi limits. IPinfo receives public IP lookups before and after the test. Provider mismatch or lookup failure prevents a new result. ICMP probes use the chosen public or private IPv4 target. If datagram ICMP fails locally, NetPulse tries raw ICMP on the same interface. See probe_method, probe_replies or probe_error on Test status. Both methods require Linux socket permissions. Ten timeouts mean 100% loss. A local error leaves the metrics unavailable. These are estimates, especially for fast lines with small samples.

New entries default to 169 MB per direction (4–512 configurable). Existing entries retain their limits. Consider data caps. Neither external service is guaranteed available.

### Optional server comparison

Auto probes Cloudflare and your configured LibreSpeed server with a 2 MiB download and a 1 MB upload each. The fastest successful pair determines both directions for that run. This opt-in sends traffic to both servers. Selection bytes count toward warm-up. Server comparison uses dynamic concurrency for Auto streams without training across different endpoints. Select one fixed server for comparable history.

### LibreSpeed timing and recovery

Auto starts with up to two workers and increases concurrency toward its limit after successful transfers. Transport errors reduce concurrency. Manual counts remain fixed. Each request has a 10-second ceiling during measurement. Variable samples can extend the scheduling window by 1, 5 or 5 seconds respectively within the original data budget. The final drain allows up to three more seconds.

Test duration shows confirmed one-second intervals, including idle seconds. Downloads track chunk arrival and commit only after payload validation. Uploads count on completed responses. The maximum upload response wait estimates the time from local writer completion to response headers. Kernel buffering affects this estimate.

- **stable** uses complete seconds after the initial second when at least three remain, variation is at most 20% and the rate agrees with the full run within 10%.
- **short** or **variable** uses total confirmed bytes over elapsed time. Small budgets on fast lines often produce short runs.
- **degraded** flags recovered errors or a late cutoff. Late data counts toward usage. A cutoff requires at least eight completed blocks, at least 90% of attempted bytes inside the window and at least two seconds of drain time.

A maximum of four transient errors per direction is allowed, fewer with low stream limits. Remaining budget funds replacements. Affected runs require at least eight confirmed blocks and 90% of attempted bytes for transport recovery. Oversized uploads (HTTP 413) consume their reservation and reduce subsequent block sizes. A failed fixed-server warm-up stops the test. Degraded directions do not train. Path mismatches abort the run.

### HTTP 429 and cooldowns

A rate-limited measurement stops immediately and keeps the last successful readings. Each connection stores a UTC deadline per service across restarts. NetPulse honors Retry-After (seconds or HTTP date) and defaults to five minutes if missing or invalid. Last error displays the retry time in Home Assistant local time. Test status includes rate_limits, limited_service and retry_at where applicable.

Manual and scheduled runs during the pause are skipped. The next normal run after expiry may proceed. No automatic catch-up run is added. An IPinfo pause blocks provider checks and therefore the whole connection. Auto server comparison skips a paused endpoint if the other configured service is available. A measurement already in progress never mixes servers.

For an independent alternative, use an authorized external [LibreSpeed backend](https://github.com/librespeed/speedtest/blob/master/doc_docker.md) over HTTPS. A server on your local LAN measures the local path. For a WAN test, place it outside the network you are measuring.
