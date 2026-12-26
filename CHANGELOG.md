## NetPulse 1.1.0

- Warm all four HTTPS connections. Use independent adaptive transfers instead of synchronized 1 MB rounds. The configured data cap still applies per direction.
- Send interface-bound ICMP echo requests in a worker. Retry with raw ICMP on local socket errors. No extra privileges requested.
- Show probe method, reply count or OS errors in sensor attributes. A local permission error remains distinct from 100% loss.
- Existing devices, entity IDs and schedules are retained. Run a fresh test after updating.

Throughput depends on the full path to Cloudflare. No correction factor is applied.
