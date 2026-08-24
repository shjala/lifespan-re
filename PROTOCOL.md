# LifeSpan treadmill BLE protocol

## Transport

BLE GATT, vendor serial-style:

| Role   | UUID                                   | Notes                          |
|--------|----------------------------------------|--------------------------------|
| Service| `0000fff0-0000-1000-8000-00805f9b34fb` | container                      |
| Write  | `0000fff2-0000-1000-8000-00805f9b34fb` | commands written here          |
| Notify | `0000fff1-0000-1000-8000-00805f9b34fb` | responses arrive here          |
| CCCD   | `00002902-...`                         | notifications enabled on fff1  |

## Command frame (app -> treadmill, on fff1)

Fixed 5 bytes:

```
A1  <opcode>  00  00  00
```

Built in `_sendCmdAsync(opcode)`: `[0xA1, opcode, 0x00, 0x00, 0x00]`.

## Response frame (treadmill -> app, on fff2)

```
A1  AA  b2  b3  b4  ...
```

`processByeData` requires `data[0] == 0xA1` and `data[1] == 0xAA`, then parses the
payload starting at index 2. The response does not echo the opcode, so the app
correlates by strict request/response ordering, it stores the pending command key,
sends one command, and interprets the next notification as that command's answer.
A client must serialize the same way (one outstanding request at a time).

## Opcodes and decoding

All opcodes are **reads/queries**. There is no start / stop / set-speed / pause
command anywhere in the app; this protocol only reads telemetry.

| Command            | Opcode | Decode (payload from index 2)                       | Result            |
|--------------------|:------:|-----------------------------------------------------|-------------------|
| unit               | `0x81` | `data[2] == 0xFF ? imperial : metric`               | unit flag         |
| speed              | `0x82` | `data[2] + data[3]/100`                              | native units      |
| distance           | `0x85` | `data[2] + data[3]/100`                              | native units      |
| heartRate          | `0x86` | `data[2]`                                            | bpm               |
| calories           | `0x87` | `data[2]*256 + data[3]`                              | kcal              |
| step               | `0x88` | `data[2]*256 + data[3]`                              | steps             |
| walkTime           | `0x89` | `data[2]*3600 + data[3]*60 + data[4]`               | seconds           |
| getEquipmentStatus | `0x91` | `data[2]` -> 3=Run, 5=Pause, else Idling/Summary    | state             |
| maxHeartRate       | `0x63` | `data[2]`                                            | bpm               |

### Units

Speed and distance come off the device as `whole + frac/100`. The app treats the
raw value as native (miles / mph) and, when its selected unit is "imperial",
multiplies by `1.60934` for display (i.e. converts to km). The client reports the
**raw** value plus the unit flag from opcode `0x81`; confirm against the console
readout on first run.

### Equipment status codes

`data[2]`: `3` = Run (belt moving), `5` = Pause, other values map to Idling /
Summary. Exact non-3/5 mapping should be confirmed live.
