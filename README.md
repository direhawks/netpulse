# NetPulse

Measure each internet connection on its own schedule and display the latest results in Home Assistant. The standalone dashboard card supports one or two links, ten themes and a visual editor. HomePulse is optional.

![NetPulse editor, compact preview and all ten themes with simulated readings](docs/dashboard.webp)

## Set up the integration

1. In HACS, add `https://github.com/direhawks/netpulse` as a custom **Integration** repository. Install NetPulse and restart Home Assistant.
2. In **Settings → Devices & services**, add NetPulse once per connection. Select the interface, confirm the provider and set a schedule. The default is 03:00 daily.
3. Press **Run test** on each device. Each interface needs a working internet route. [Network setup, measurements and data usage](docs/integration.md).

## Dashboard card preview

This preview is separate from the 1.1.0 integration package. Open [demo.html](frontend/demo.html) locally alongside [netpulse-card.js](frontend/netpulse-card.js) to try sample data.

1. Copy the JavaScript file to `/config/www/netpulse-card.js`. In **Settings → Dashboards → Resources**, add `/local/netpulse-card.js` as a JavaScript module and refresh the browser.
2. Add **NetPulse** to a dashboard. In **Connections**, choose the **Speed** sensor per link. Optionally select a separate WAN status sensor for Active, Standby or Offline. Otherwise the label reports test status.
3. Choose a theme, adjust typography and spacing, then save. **Original kompakt** is the default. Tap a connection for sensor details. Instrument and Spektrum use the configured download scale.

## Dansk

Vælg **Hastighed** for hver forbindelse og eventuelt en statussensor. Vælg **Original kompakt** for at vise navn og status på samme linje. Under **Visning** kan du slå ping, tidspunkt, jitter og pakketab til eller fra. Kortet viser den seneste vellykkede måling. Et advarselstegn viser, at seneste forsøg fejlede eller blev sprunget over.
