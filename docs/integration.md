# NetPulse

Scheduled, interface-bound internet measurements for Home Assistant on Linux. Each connection has its own device, ten sensors and a test button. No router switching or route changes.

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

## HomePulse

[DUO example](../examples/homepulse.json) uses placeholder entity IDs. Pick the actual sensors under each device. Keep your existing primary status, icons and colors. Enable show_secondary and show_secondary2 on the group. Add these fields to each button, replacing the IDs.

~~~yaml
secondary_entity: sensor.fiber_speed
secondary2_entity: sensor.fiber_test_details
~~~

Speed shows download and upload. Test details includes time and latency with a warning after failed or skipped attempts. Individual sensors expose download, upload, ping, jitter, loss, last successful test, status and provider.

## Measurement and privacy

Four parallel HTTPS transfers to speed.cloudflare.com estimate application throughput including protocol delays and local Wi-Fi limits. IPinfo receives public IP lookups before and after the test. Provider mismatch or lookup failure prevents a new result. ICMP probes use the chosen public IPv4 target. If datagram ICMP fails locally, NetPulse tries raw ICMP on the same interface. See probe_method, probe_replies or probe_error on Test status. Both methods require Linux socket permissions. Ten timeouts mean 100% loss. A local error leaves the metrics unavailable. These are estimates, especially for fast lines with small samples.

Default transfer budget is 64 MB per direction (4–512 configurable), about 128 MB per completed test plus warmup and overhead. Consider data caps. Neither external service is guaranteed available.

## Dansk

Tilføj NetPulse én gang pr. forbindelse under Indstillinger → Enheder og tjenester. Vælg netværkskort, bekræft udbyderen, og vælg tidspunkt og interval. Standard er hver nat kl. 03.00. Brug Konfigurer til at ændre valgene. Prøv først en manuel test. Hvis reserveforbindelsen kun har en rute til antennen, skal værten også have en separat internetrute til trafik bundet til Wi-Fi. NetPulse ændrer ikke dine netværksindstillinger.
