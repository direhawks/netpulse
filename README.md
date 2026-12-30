![NetPulse](custom_components/netpulse/brand/icon.png)

# NetPulse

Measure each internet connection on its own schedule and display the latest results in Home Assistant. The standalone dashboard card supports one or two links, ten themes and a visual editor. HomePulse is optional.

![NetPulse editor, compact preview and all ten themes with simulated readings](docs/dashboard.webp)

## Set up the integration

1. In HACS, add `https://github.com/direhawks/netpulse` as a custom **Integration** repository. Install NetPulse and restart Home Assistant.
2. In **Settings → Devices & services**, add NetPulse once per connection. Select the interface, confirm the provider and set a schedule. The default is 03:00 daily.
3. Press **Run test** on each device. Each interface needs a working internet route. For VPNs and private ping targets, see [VPN setup](docs/integration.md#vpn-and-private-ping-targets). [Network setup, measurements and data usage](docs/integration.md).

## Measurement settings

New and existing uncapped LibreSpeed connections run the [official LibreSpeed CLI v1.0.15](https://github.com/librespeed/speedtest-cli/releases/tag/v1.0.15) directly. NetPulse automatically downloads the pinned Linux ARM64 or x86-64 executable from GitHub on first use and verifies its checksum. The cache requires execute permission, without changes to Home Assistant protection mode. Three streams run for 15 seconds each way plus startup and probes. A full test may use several GB.

- **Schedule and actions** controls timing, guard and optional script.
- **Network and VPN** checks the provider, source address, gateway and expected exit.
- **Test server** accepts an optional HTTPS backend. Leave blank for Amsterdam or Frankfurt.

**Asus Speed Test** is available in the existing connection's Test server settings when Home Assistant has `button.speed_test_run`, `sensor.speed_test_download`, `sensor.speed_test_upload`, `sensor.speed_test_latency` and `sensor.speed_test_last_test`. It runs directly on the router, waits up to three minutes for a fresh result and updates the existing NetPulse Speed, Download, Upload, Ping and Last test sensors without changing entity IDs or dashboard settings. The existing scheduled tests keep running on the selected backend, including nightly ASUS tests. NetPulse also observes new ASUS results produced by the router UI or its Home Assistant button, without starting another test. External results are imported once, after a valid snapshot settles, only while the configured WAN guard is active. When multiple NetPulse connections exist, external imports require a guard. A router-UI test has no observable start time, so external imports are conservatively ignored if the WAN changed in the previous three minutes. A Home Assistant button press supplies the actual start time. It measures the router's active WAN; use distinct WAN guards for dual-WAN connections. It cannot verify a custom host/VPN route, ASN or enforce a cap. Jitter, packet loss and transferred data are not supplied by ASUS and remain unknown.

**Starlink Speed Test** uses the Starlink router's local gRPC API at its standard address (`192.168.1.1:9000`). Choose the interface that already reaches that router; configuration verifies the API with a read-only request. No VPN, routing or router changes are made. The selected interface must match the host's actual route to the router. Scheduled tests and external results work irrespective of the ASUS WAN guard because the endpoint is Starlink itself. A local status query every 30 seconds notices new test IDs; old undated results at startup are not imported. The test uses the arithmetic mean of the router's valid throughput samples (the official app's aggregation is not published); raw samples and test ID are retained as attributes. Latency is the fresh PoP ping from a single official Starlink integration sensor, not speed-test server latency, and is unknown if unavailable. Jitter, loss and data usage are unknown. No data cap or internet ASN/VPN verification applies to this native router method. The local API may vary by firmware.

**iPerf3 Speed Test** measures an existing private VPN/LAN path to a router with iPerf3 and SSH, not the remote provider's internet speed. The remote server is started on demand for each direction, bound to its private address, exits after one test and has a 40-second watchdog. HA Core uses its system iPerf3 and OpenSSH clients, without downloaded executables or a new Python dependency. Four TCP streams run for 10 seconds per direction; receiver throughput, byte counts and retransmissions are recorded, and ICMP probes measure the private target. Existing sensors, schedule, guard, history and dashboard are reused. The actual private kernel route is checked before and after each direction; the old internet-route/ASN/exit/cap settings are preserved for rollback, not used for this private test. No public endpoints, IPinfo calls or routing/firewall changes. [Secure SSH setup and diagnostics](docs/integration.md#iperf3-speed-test).

Existing Cloudflare, Compare both and capped entries keep their settings. The provider selector offers Starlink and iPerf3 alongside the previous methods; legacy data caps remain hidden for uncapped entries. To opt in permanently, select LibreSpeed if shown and set any existing cap to 0. Check **Test duration** for `method: librespeed_cli` and `cli_version: 1.0.15`. Failed CLI runs never silently switch engines.

[Measurement methods, data usage and privacy](docs/integration.md#measurement-methods)

## Dashboard card

The integration registers the card automatically. After a HACS update, restart Home Assistant and refresh the browser. No manual resources or YAML are required. If you installed the preview manually, remove that old resource first.

1. Edit a dashboard and select **Add card → NetPulse**.
2. In **Connections**, choose the **Speed** sensor per link. Optionally select a separate WAN status sensor for Active, Standby or Offline. Otherwise the label reports test status.
3. Choose a theme, adjust typography and spacing, then save. **Original compact** is the default. Tap a connection for sensor details. Instrument and Spectrum use the configured download scale.

## Troubleshooting

Check **Test duration** for the selected server, per-second samples and quality. A warning on the card can also indicate a degraded result.

For **HTTP 429**, check **Last error** for the earliest retry time. [Cooldowns and alternative servers](docs/integration.md#http-429-and-cooldowns).

Open the connection's **Last error** sensor for the last failure stage, UTC timestamp, interface, expected and detected ASN, provider (when available), HTTP status and timeout flag. After a successful run the state returns to OK. The previous failure remains in its attributes. **Test status** and **Test details** show current failure attributes only. A skipped test reports its guard or provider mismatch separately. No log-level changes are needed.

## Server selection

**Test duration** reports the server, data usage, method and quality. **Reset server selection** forgets the automatically selected LibreSpeed server for this connection. The next test will compare the two public endpoints again. Existing sensor and button IDs are preserved.

VPN exit checks support both public IPv4 and dynamic DNS names. See [VPN checks and timing diagnostics](docs/integration.md#vpn-and-private-ping-targets).
