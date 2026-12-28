"""Validate the public HomePulse example and both UI languages."""

import json
from pathlib import Path

root = Path("custom_components/netpulse")
assert json.loads((root / "manifest.json").read_text())["config_flow"]
for lang in ("da", "en"):
    tr = json.loads((root / "translations" / f"{lang}.json").read_text())
    for key in ("summary", "details", "status", "last_test"):
        assert tr["entity"]["sensor"][key]["name"]
    assert (
        tr["options"]["step"]["init"]
        == tr["config"]["step"]["user"]
        == tr["config"]["step"]["reconfigure"]
    )
    step = tr["config"]["step"]["user"]
    assert set(step["sections"]) == {"network", "schedule", "measurement", "advanced"}
    fields = set(step["data"])
    for group in step["sections"].values():
        assert group["name"] and fields.isdisjoint(group["data"])
        fields.update(group["data"])
    assert fields == {
        "name",
        "interface",
        "asn",
        "enabled",
        "start",
        "hours",
        "limit",
        "profile",
        "streams",
        "upload_streams",
        "adaptive",
        "backend",
        "server",
        "ping_host",
        "source_ip",
        "gateway",
        "expected_ip",
        "guard",
        "required_state",
        "notify",
    }
card = json.loads(Path("examples/homepulse.json").read_text())
group = card["groups"][0]
assert group["layout"] == "duo" and group["columns"] == len(group["items"]) == 2
for item in group["items"]:
    assert item["secondary_entity"].endswith("_speed")
    assert item["secondary2_entity"].endswith("_test_details")
    assert item["entity"] != item["secondary_entity"]

module = (root / "netpulse-card.js").read_text()
assert 'customElements.define("netpulse-card"' in module
assert 'customElements.define("netpulse-editor"' in module
assert "window.customCards.push" in module
assert (
    "../custom_components/netpulse/netpulse-card.js"
    in Path("frontend/demo.html").read_text()
)
