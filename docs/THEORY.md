# Theory and measurement limits

## The sensing idea

In a room, a transmitted 2.4 GHz packet reaches a receiver through more than its direct path. It also reflects from walls, furniture, ceilings, and other objects. The receiver observes the sum of those paths. A person moving through one or more paths changes their delay, phase, attenuation, or scattering contribution; the combined received channel can therefore change even when the ESP32 nodes do not move.

![Multipath field concept](assets/multipath-field.svg)

This is the physical premise behind NousFlux. The system does **not** assume that a particular RSSI or CSI change is a unique human signature. It asks a narrower question: *is the measured radio field changing more than its calibrated local background, while the link is healthy enough to support that conclusion?*

## What the nodes can measure

The exact firmware determines which features are available. The current protocol can ingest:

| Measurement | Meaning | Value to NousFlux | Limitation |
|---|---|---|---|
| Packet RSSI | Received packet-power estimate | Coarse link-change evidence and health | Quantized; affected by gain control and interference |
| Noise estimate | Receiver-reported noise level | Interference/quality context | Not a calibrated spectrum measurement |
| TX/RX counters and sequence numbers | Packet delivery and loss | Distinguishes missing evidence from stillness | Loss can be caused by congestion or firmware faults |
| CSI amplitude vectors | Per-packet channel response features, where firmware exposes them | Richer short-window change statistics | Not inherently a range or angle measurement |
| Pi Wi-Fi link statistics | Host connection RSSI/rate | Independent context channel | Different radio, path, and timing from the ESP32 pair |

Espressif documents CSI reception for supported ESP32 Wi-Fi configurations through `esp_wifi_set_csi_rx_cb`, `esp_wifi_set_csi_config`, and `esp_wifi_set_csi`. CSI buffers are callback-scoped, so firmware must copy or queue data promptly. See the [ESP-IDF CSI documentation](https://docs.espressif.com/projects/esp-idf/en/latest/esp32/api-guides/wifi-driver/wifi-vendor-features.html).

## Evidence score

For a scalar stream \(x_t\), NousFlux evaluates recent variation relative to a learned quiet floor. One useful component is

\[
v_t = \operatorname{Var}(x_{t-W+1},\ldots,x_t), \qquad
s_t = \max(0,\sqrt{v_t}/\max(\bar{x}_t,1)-\tau_t)
\]

where \(W\) is the analysis window and \(\tau_t\) is derived from a slowly updated quiet baseline. CSI features can use the same structure after normalizing bins against their own baseline.

A motion score is considered only when a separate sensing-quality gate is acceptable. Quality falls when packet rate collapses, sequence gaps grow, serial input disappears, a receiver is stale, or noise/link values become abnormal. In that state, the correct result is **insufficient evidence**, not “no movement.”

## Why reciprocal probing matters

Node A → B and B → A measurements share part of the propagation environment but use different receive chains and different moments in time. Agreement can strengthen evidence; disagreement can flag receiver-specific gain changes, interference, timing mismatch, or a weak channel. Reciprocal data does not create phase synchronization or turn two commodity nodes into an angle-of-arrival array.

## Interpreting the map

The scope is a decision/evidence display, not a room map. A directional or level marker is only a manual label or a model output trained against labels. It must remain visibly uncertain until evaluation recordings from a different session or placement demonstrate useful generalization.

## References

- Espressif, [Wi-Fi CSI vendor features](https://docs.espressif.com/projects/esp-idf/en/latest/esp32/api-guides/wifi-driver/wifi-vendor-features.html).
- Espressif, [ESP-NOW API](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/network/esp_now.html).
- Wang et al., [WiMonitor: Continuous Long-Term Human Vitality Monitoring Using Commodity Wi-Fi Devices](https://pmc.ncbi.nlm.nih.gov/articles/PMC7865764/), background on indoor multipath and CSI sensing.
