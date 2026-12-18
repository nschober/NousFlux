# Operating process

![NousFlux operating process](assets/operating-process.svg)

## 1. Prepare a deployment

1. Place the two ESP32 nodes where they can remain physically fixed for the intended test.
2. Connect both USB data cables to the host or powered hub.
3. Confirm that each node appears as a serial device and is running compatible reciprocal firmware.
4. Start NousFlux. The top data strip should show two active serial devices and packet counters that advance.

If either node is stale, packet counters do not advance, or serial input is absent, resolve that before interpreting the plot.

## 2. Establish an empty baseline

1. Keep the monitored area still and click **Calibrate Empty** for the relevant level.
2. Leave the area empty for a representative interval. Include ordinary static background traffic, but do not include intentional test movement.
3. Wait for calibration to complete. The dashboard should report a calibrated condition and live packet flow.

Calibration describes this specific installation. Moving either node, changing an antenna, opening a nearby door, or materially changing furniture should trigger a new baseline.

## 3. Collect labeled trials

1. Record an empty control interval.
2. Conduct one movement route at a time.
3. Press the matching level/direction label only when the movement occurs.
4. Record a later empty interval and a second route set that is not used for tuning.

The labels are ground truth supplied by the operator. They are not evidence that the radio has independently located a person.

## 4. Review evidence

The dashboard combines:

- **Link health:** serial freshness, packet reception, receiver noise/RSSI context.
- **Motion evidence:** variation relative to the empty baseline.
- **Manual labels:** operator-provided records.
- **Model output:** an optional local classification estimate based on saved labels.

Treat low sensing quality as unavailable. Do not convert a lack of packets or a weak link into a no-motion result.

## 5. Evaluate before relying on it

Hold out separate recordings from threshold selection and model fitting. Test at minimum:

- Empty room
- Walking in the intended region
- Small movement
- Movement outside the intended region
- Doors, fans, HVAC, nearby Wi-Fi traffic, and temporary link loss

Report detection rate, false alarms per hour, decision delay, and unavailable-sensing time separately. No accuracy figure should be published until it comes from these recorded, held-out trials.
