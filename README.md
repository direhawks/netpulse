![NetPulse](custom_components/netpulse/brand/icon.png)

# NetPulse

Measure each internet connection on its own schedule and display the latest results in Home Assistant. The standalone dashboard card supports one or two links, ten themes and a visual editor. HomePulse is optional.

![NetPulse editor, compact preview and all ten themes with simulated readings](docs/dashboard.webp)

## Set up the integration

1. In HACS, add `https://github.com/direhawks/netpulse` as a custom **Integration** repository. Install NetPulse and restart Home Assistant.
2. In **Settings → Devices & services**, add NetPulse once per connection. Select the interface, confirm the provider and set a schedule. The default is 03:00 daily.
3. Press **Run test** on each device. Each interface needs a working internet route. For VPNs and private ping targets, see [VPN setup](docs/integration.md#vpn-and-private-ping-targets). [Network setup, measurements and data usage](docs/integration.md).

## Measurement settings

Under **Configure**, select Quick, Normal or Precise and Auto or 4–16 streams separately for download and upload. Cloudflare works out of the box. You can also use your own HTTPS LibreSpeed backend. See [profiles and traffic accounting](docs/integration.md#profiles). Run a fresh test to populate the duration and data sensors.

## Dashboard card

The integration registers the card automatically. After a HACS update, restart Home Assistant and refresh the browser. No manual resources or YAML are required. If you installed the preview manually, remove that old resource first.

1. Edit a dashboard and select **Add card → NetPulse**.
2. In **Connections**, choose the **Speed** sensor per link. Optionally select a separate WAN status sensor for Active, Standby or Offline. Otherwise the label reports test status.
3. Choose a theme, adjust typography and spacing, then save. **Original kompakt** is the default. Tap a connection for sensor details. Instrument and Spektrum use the configured download scale.

## Dansk

Opdater via HACS, genstart Home Assistant og genindlæs siden. Vælg **Rediger dashboard → Tilføj kort → NetPulse**. Vælg **Hastighed** for hver forbindelse og eventuelt en statussensor. Vælg **Original kompakt** for at vise navn og status på samme linje. Under **Visning** kan du slå ping, tidspunkt, jitter og pakketab til eller fra. Kortet viser den seneste vellykkede måling. Et advarselstegn viser, at seneste forsøg fejlede eller blev sprunget over.

### Troubleshooting
Open the connection's **Last error** sensor for the last failure stage, UTC timestamp, interface, expected and detected ASN, provider (when available), HTTP status and timeout flag. After a successful run the state returns to OK. The previous failure remains in its attributes. **Test status** and **Test details** show current failure attributes only. A skipped test reports its guard or provider mismatch separately. No log-level changes are needed.

### Learning Auto
Choose Auto independently for download or upload. NetPulse compares regular successful tests over time and relearns after sustained drops. Check **Download streams** and **Upload streams** on the device. **Reset calibration** clears only this connection’s learning. [Learning rules and data usage](docs/integration.md#learning-in-auto).

VPN exit checks support both public IPv4 and dynamic DNS names. See [VPN checks and timing diagnostics](docs/integration.md#vpn-and-private-ping-targets).
