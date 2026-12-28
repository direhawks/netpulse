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

Select **Configure** for each connection. Existing entries retain their settings. New entries use Recommended with Auto streams. Find manual controls under Advanced measurement. Compare like-for-like runs on the same server and network path. A VPN measures the tunnel as well as the line.

| Profile | Window per direction | Cloudflare warm-up per stream |
| --- | --- | --- |
| Quick | 3 s | 25 kB |
| Recommended (Normal) | 7 s | 100 kB |
| Precise | 15 s | 250 kB |

Each direction stops scheduling work when its window or shared MB budget is reached. Outstanding requests finish first. A larger window cannot extend a test that has exhausted the budget. The Precise profile favors longer samples and does not guarantee a particular accuracy. Choose auto, 4, 8, 12 or 16 streams independently for download and upload. Older entries keep their shared count until edited. Higher concurrency may increase CPU use. Adaptive mode sizes the next request from each stream's last speed. Fixed mode uses up to 2 MB per block. Uploads share an immutable 256 KiB buffer.

### Learning in Auto

Each connection learns download and upload independently. A short calibration seeds the first run. Subsequent successful tests rotate through eligible counts (4, 8, 12, 16), without extra full tests. After three samples per count, Auto chooses the lowest count within 5% of the best median. With all four choices this takes 12 successful runs. During learning, results may vary as concurrency changes. Speeds are always measured directly.

The baseline is the median of up to seven recent accepted speeds at the selected count. Three consecutive successful measurements more than 20% below it trigger a fresh start in that direction on the next run. Failed and skipped tests do not train. Changing server, profile, budget or adaptive sizing starts fresh. Switching a direction to manual clears its learning. Schedule edits and restarts preserve progress.

Download streams and Upload streams show the last successful test. Attributes show phase, samples per count during learning, consecutive drops and next count (empty before calibration). Reset calibration clears only this connection's learning after any active test. Last readings and settings stay intact.

Auto warms up with at most four requests per direction. Initial calibration compares four and eight streams in 12 requests. Subsequent full runs can still learn 12 and 16 streams. Short calibration adds up to 8 MB per direction on Cloudflare. LibreSpeed downloads use whole MiB and skip candidate batches larger than the budget (up to 12 MiB extra). Warm-up and calibration count toward data used outside the measurement budget.

Adaptive Cloudflare downloads cap requests at 8 MB. If a larger-than-initial block returns HTTP 403, the remaining work uses the initial size of at most 2 MB. Another 403 on a small block stops the test. Test duration reports download_fallback when recovery was needed.

For LibreSpeed supply the HTTPS directory containing garbage.php and empty.php, for example `https://your-server.example/backend`. Only use a server you control or have permission to test. No credentials, query strings or redirects. Allow POST requests up to 2 MB. LibreSpeed downloads use whole MiB blocks, so a small budget can reduce the number of active streams. Its download warm-up uses one MiB per warmed stream, limited to one stream per 8 MB of budget (minimum one). IPinfo still checks the public provider before and after the test.

**Test duration** measures elapsed seconds including provider checks, ping and warm-up, excluding queue time. **Test data used** counts completed download and upload test payload in decimal MB, including warm-up. It excludes transport overhead, replies to uploads, ping, provider lookups and failed attempts. It is not a billing counter. Attributes include raw bytes, seconds per direction, stream counts, server and profile. Values refer to the last successful run.

## Measurement and privacy

Parallel HTTPS transfers to the selected server estimate application throughput including protocol delays and local Wi-Fi limits. IPinfo receives public IP lookups before and after the test. Provider mismatch or lookup failure prevents a new result. ICMP probes use the chosen public or private IPv4 target. If datagram ICMP fails locally, NetPulse tries raw ICMP on the same interface. See probe_method, probe_replies or probe_error on Test status. Both methods require Linux socket permissions. Ten timeouts mean 100% loss. A local error leaves the metrics unavailable. These are estimates, especially for fast lines with small samples.

Default transfer budget is 64 MB per direction (4–512 configurable), about 128 MB per completed test plus warmup and overhead. Consider data caps. Neither external service is guaranteed available.

### Optional server comparison

Auto probes Cloudflare and your configured LibreSpeed server with a 1 MiB download and a 250 kB upload each. The fastest successful pair determines both directions for that run. This opt-in sends traffic to both servers. Selection bytes count toward warm-up. Server comparison uses dynamic concurrency for Auto streams without training across different endpoints. Select one fixed server for comparable history.

### Timing and recovery

Auto starts with up to four workers and increases concurrency toward its limit after successful transfers. Transport errors reduce concurrency. Manual counts remain fixed. Each request has a 10-second ceiling during measurement. Variable samples can extend the scheduling window by 1, 2 or 5 seconds respectively within the original data budget. The final drain allows up to three more seconds.

Test duration shows confirmed one-second intervals, including idle seconds. Downloads track chunk arrival and commit only after payload validation. Uploads count on completed responses. The maximum upload response wait estimates the time from local writer completion to response headers. Kernel buffering affects this estimate.

- **stable** uses complete seconds after the initial second when at least three remain, variation is at most 20% and the rate agrees with the full run within 10%.
- **short** or **variable** uses total confirmed bytes over elapsed time. Small budgets on fast lines often produce short runs.
- **degraded** flags recovered errors or a late cutoff. Late data counts toward usage. A cutoff requires at least eight completed blocks, at least 90% of attempted bytes inside the window and at least two seconds of drain time.

A maximum of four transient errors per direction is allowed, fewer with low stream limits. Remaining budget funds replacements. Affected runs require at least eight confirmed blocks and 90% of attempted bytes for transport recovery. Oversized uploads (HTTP 413) consume their reservation and reduce subsequent block sizes. Warm-up and calibration tolerate at most one transient failure per four requests. Degraded directions do not train. Path mismatches abort the run.

### HTTP 429 and cooldowns

A rate-limited measurement stops immediately and keeps the last successful readings. Each connection stores a UTC deadline per service across restarts. NetPulse honors Retry-After (seconds or HTTP date) and defaults to five minutes if missing or invalid. Last error displays the retry time in Home Assistant local time. Test status includes rate_limits, limited_service and retry_at where applicable.

Manual and scheduled runs during the pause are skipped. The next normal run after expiry may proceed. No automatic catch-up run is added. An IPinfo pause blocks provider checks and therefore the whole connection. Auto server comparison skips a paused endpoint if the other configured service is available. A measurement already in progress never mixes servers.

For an independent alternative, use an authorized external [LibreSpeed backend](https://github.com/librespeed/speedtest/blob/master/doc_docker.md) over HTTPS. A server on your local LAN measures the local path. For a WAN test, place it outside the network you are measuring.
