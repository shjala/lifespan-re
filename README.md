# LifeSpan treadmill Linux client

Read-only BLE telemetry client for LifeSpan treadmills, See PROTOCOL.md for the wire format.

Th protocol only reads the treadmill (speed, distance, steps, calories, time, 
heart rate, run/pause state). It has no start / stop / set-speed command, 
so this client cannot drive the belt.

## Install
    python3 -m venv venv && . venv/bin/activate
    pip install -r requirements.txt

## Use
    python client.py scan
    python client.py monitor --address AA:BB:CC:DD:EE:FF
    python client.py monitor --address ... --raw     # log raw frames to verify

If the treadmill isn't found by name, wake the console/belt first (BLE only
advertises when active). If writes error, add --write-no-response.
