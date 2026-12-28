![NetPulse](custom_components/netpulse/brand/icon.png)

# NetPulse

Measure each internet connection on its own schedule and display the latest results in Home Assistant. The standalone dashboard card supports one or two links, ten themes and a visual editor. HomePulse is optional.

![NetPulse editor, compact preview and all ten themes with simulated readings](docs/dashboard.webp)

## Set up the integration

1. In HACS, add `https://github.com/direhawks/netpulse` as a custom **Integration** repository. Install NetPulse and restart Home Assistant.
2. In **Settings → Devices & services**, add NetPulse once per connection. Select the interface, confirm the provider and set a schedule. The default is 03:00 daily.
3. Press **Run test** on each device. Each interface needs a working internet route. For VPNs and private ping targets, see [VPN setup](docs/integration.md#vpn-and-private-ping-targets). [Network setup, measurements and data usage](docs/integration.md).

## Measurement settings

Cloudflare runs a fixed sequence of samples and reports the 90th percentile. A full test transfers about 216 MB. Existing entries keep their settings. The interface follows your Home Assistant language (English or Danish).

- **Schedule and actions** sets the time, interval, guard and optional script.
- **Network and VPN** checks the provider, source address, gateway and expected exit.
- **Test server and data usage** defaults to Cloudflare and a 169 MB cap per direction for new connections. Auto compares Cloudflare with an authorized HTTPS LibreSpeed server you supply.
- **LibreSpeed · advanced** controls parallel transfers and windows for LibreSpeed only.

See [measurement quality and traffic accounting](docs/integration.md#profiles). Existing budgets below 169 MB shorten the Cloudflare series. Check the method attribute on Test duration for cloudflare_p90 or librespeed.

## Dashboard card

The integration registers the card automatically. After a HACS update, restart Home Assistant and refresh the browser. No manual resources or YAML are required. If you installed the preview manually, remove that old resource first.

1. Edit a dashboard and select **Add card → NetPulse**.
2. In **Connections**, choose the **Speed** sensor per link. Optionally select a separate WAN status sensor for Active, Standby or Offline. Otherwise the label reports test status.
3. Choose a theme, adjust typography and spacing, then save. **Original compact** is the default. Tap a connection for sensor details. Instrument and Spectrum use the configured download scale.

## Troubleshooting

Check **Test duration** for the selected server, per-second samples and quality. A warning on the card can also indicate a degraded result.

For **HTTP 429**, check **Last error** for the earliest retry time. [Cooldowns and alternative servers](docs/integration.md#http-429-and-cooldowns).

Open the connection's **Last error** sensor for the last failure stage, UTC timestamp, interface, expected and detected ASN, provider (when available), HTTP status and timeout flag. After a successful run the state returns to OK. The previous failure remains in its attributes. **Test status** and **Test details** show current failure attributes only. A skipped test reports its guard or provider mismatch separately. No log-level changes are needed.

## LibreSpeed automatic streams

Choose Auto independently for download or upload. NetPulse adjusts concurrency during the run. There is no separate calibration series. **Test duration** reports test requests, payload bytes and the selected server. Check **Download streams** and **Upload streams** on the device. **Reset calibration** clears only this connection’s learning. [Learning rules and data usage](docs/integration.md#learning-in-auto).

VPN exit checks support both public IPv4 and dynamic DNS names. See [VPN checks and timing diagnostics](docs/integration.md#vpn-and-private-ping-targets).
