#!/usr/bin/env python3
"""
LifeSpan treadmill BLE client for Linux.

Reverse-engineered from the LifeSpan Fit app. This protocol is read-only:
it polls the treadmill for speed, distance, steps, calories, time, heart rate
and running state. There is no start/stop/set-speed command in the app, so this
client cannot control the belt.

See PROTOCOL.md for the wire format.

Usage:
    python lifespan.py scan
    python lifespan.py monitor [--address AA:BB:CC:DD:EE:FF] [--interval 1.0] [--raw]

Requires: bleak  (pip install bleak)
"""

import argparse
import asyncio
from dataclasses import dataclass, field

from bleak import BleakClient, BleakScanner
from bleak.backends.characteristic import BleakGATTCharacteristic

SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
# Device GATT: fff2 = write, fff1 = notify
WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"

HEADER = 0xA1
RESP_MARK = 0xAA

# opcode -> logical name
CMD_UNIT = 0x81
CMD_SPEED = 0x82
CMD_DISTANCE = 0x85
CMD_HEART_RATE = 0x86
CMD_CALORIES = 0x87
CMD_STEP = 0x88
CMD_WALK_TIME = 0x89
CMD_STATUS = 0x91
CMD_MAX_HEART_RATE = 0x63

# names the treadmill may advertise with
NAME_HINTS = ("lifespan", "c3-dt", "c3g", "tm", "ls-")

def _build_cmd(opcode: int) -> bytes:
    return bytes([HEADER, opcode, 0x00, 0x00, 0x00])

def _status_from_code(code: int) -> str:
    return {3: "Run", 5: "Pause"}.get(code, f"Idle/Summary({code})")

@dataclass
class Telemetry:
    speed: float | None = None          # raw device units (see PROTOCOL.md)
    distance: float | None = None       # raw device units
    steps: int | None = None
    calories: int | None = None
    time_s: int | None = None           # seconds
    heart_rate: int | None = None
    status: str | None = None
    unit: str | None = None             # "imperial" | "metric"
    raw: dict = field(default_factory=dict)  # opcode -> raw response bytes

    def time_hms(self) -> str:
        if self.time_s is None:
            return "--:--:--"
        h, rem = divmod(self.time_s, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"


class ProtocolError(Exception):
    pass

class LifeSpanTreadmill:
    """
    Serialized request/response BLE client. One command is outstanding at a
    time; the next notification is taken as its answer (as the app does).
    """

    def __init__(self, address: str, timeout: float = 4.0, response: bool = True,
                 log_raw: bool = False):
        self.address = address
        self.timeout = timeout
        self._response = response
        self._client: BleakClient | None = None
        self._lock = asyncio.Lock()
        self._pending: asyncio.Future | None = None
        self._log_raw = log_raw

    async def __aenter__(self):
        await self.connect(dump=self._log_raw)
        return self

    async def __aexit__(self, *exc):
        await self.disconnect()

    async def connect(self, dump: bool = False):
        self._client = BleakClient(self.address)
        await self._client.connect()

        chars = {}
        for svc in self._client.services:
            for ch in svc.characteristics:
                chars[ch.uuid.lower()] = ch
        if dump:
            print("GATT table:")
            for svc in self._client.services:
                print(f"  service {svc.uuid}")
                for ch in svc.characteristics:
                    print(f"    char {ch.uuid}  {','.join(ch.properties)}")

        if NOTIFY_UUID not in chars:
            raise ProtocolError(
                f"notify char {NOTIFY_UUID} not found. Present: {sorted(chars)}"
            )
        if WRITE_UUID not in chars:
            raise ProtocolError(
                f"write char {WRITE_UUID} not found. Present: {sorted(chars)}"
            )
        await self._client.start_notify(NOTIFY_UUID, self._on_notify)

    async def disconnect(self):
        if self._client and self._client.is_connected:
            try:
                await self._client.stop_notify(NOTIFY_UUID)
            except Exception:
                pass
            await self._client.disconnect()
        self._client = None

    def _on_notify(self, _char: BleakGATTCharacteristic, data: bytearray):
        if self._log_raw:
            print("  <- " + data.hex(" "))
        fut = self._pending
        if fut is not None and not fut.done():
            fut.set_result(bytes(data))

    async def _query(self, opcode: int) -> bytes:
        if not self._client or not self._client.is_connected:
            raise ProtocolError("not connected")
        async with self._lock:
            loop = asyncio.get_running_loop()
            self._pending = loop.create_future()
            if self._log_raw:
                print(f"  -> a1 {opcode:02x} 00 00 00")
            await self._client.write_gatt_char(
                WRITE_UUID, _build_cmd(opcode), response=self._response
            )
            try:
                data = await asyncio.wait_for(self._pending, self.timeout)
            finally:
                self._pending = None
        if len(data) < 3 or data[0] != HEADER or data[1] != RESP_MARK:
            raise ProtocolError(f"bad response frame: {data.hex(' ')}")
        return data

    async def read_speed(self) -> float:
        d = await self._query(CMD_SPEED)
        return d[2] + d[3] / 100.0

    async def read_distance(self) -> float:
        d = await self._query(CMD_DISTANCE)
        return d[2] + d[3] / 100.0

    async def read_steps(self) -> int:
        d = await self._query(CMD_STEP)
        return d[2] * 256 + d[3]

    async def read_calories(self) -> int:
        d = await self._query(CMD_CALORIES)
        return d[2] * 256 + d[3]

    async def read_time(self) -> int:
        d = await self._query(CMD_WALK_TIME)
        return d[2] * 3600 + d[3] * 60 + d[4]

    async def read_heart_rate(self) -> int:
        d = await self._query(CMD_HEART_RATE)
        return d[2]

    async def read_status(self) -> str:
        d = await self._query(CMD_STATUS)
        return _status_from_code(d[2])

    async def read_unit(self) -> str:
        d = await self._query(CMD_UNIT)
        return "imperial" if d[2] == 0xFF else "metric"

    async def poll(self, log_raw: bool = False) -> Telemetry:
        """Read the full telemetry set once, serialized."""
        self._log_raw = log_raw
        t = Telemetry()
        readers = [
            ("status", CMD_STATUS, lambda d: _status_from_code(d[2])),
            ("unit", CMD_UNIT, lambda d: "imperial" if d[2] == 0xFF else "metric"),
            ("speed", CMD_SPEED, lambda d: d[2] + d[3] / 100.0),
            ("distance", CMD_DISTANCE, lambda d: d[2] + d[3] / 100.0),
            ("time_s", CMD_WALK_TIME, lambda d: d[2] * 3600 + d[3] * 60 + d[4]),
            ("calories", CMD_CALORIES, lambda d: d[2] * 256 + d[3]),
            ("steps", CMD_STEP, lambda d: d[2] * 256 + d[3]),
        ]
        for attr, opcode, decode in readers:
            try:
                d = await self._query(opcode)
                t.raw[opcode] = d
                setattr(t, attr, decode(d))
            except (ProtocolError, asyncio.TimeoutError) as e:
                t.raw[opcode] = str(e)
        return t

def _looks_like_lifespan(name: str | None) -> bool:
    if not name:
        return False
    low = name.lower()
    return any(h in low for h in NAME_HINTS)

async def cmd_scan(args):
    print("Scanning 8s...")
    devices = await BleakScanner.discover(timeout=8.0, return_adv=True)
    rows = []
    for addr, (dev, adv) in devices.items():
        has_svc = SERVICE_UUID.lower() in [u.lower() for u in (adv.service_uuids or [])]
        if has_svc or _looks_like_lifespan(adv.local_name) or _looks_like_lifespan(dev.name):
            rows.append((adv.rssi, addr, adv.local_name or dev.name or "?", "fff0" if has_svc else ""))
    if not rows:
        print("No LifeSpan-like devices found. Re-run near the treadmill, belt awake.")
        print("(Nothing advertising service fff0 or a LifeSpan/C3-DT/TM name.)")
        return
    for rssi, addr, name, svc in sorted(rows, reverse=True):
        print(f"  {addr}  rssi={rssi:>4}  {name:<24} {svc}")

async def cmd_monitor(args):
    address = args.address
    if not address:
        print("No --address given; scanning for one...")
        found = await BleakScanner.find_device_by_filter(
            lambda d, adv: SERVICE_UUID.lower() in [u.lower() for u in (adv.service_uuids or [])]
            or _looks_like_lifespan(adv.local_name),
            timeout=10.0,
        )
        if not found:
            print("Could not find a treadmill. Pass --address from `scan`.")
            return
        address = found.address
        print(f"Using {address}")

    async with LifeSpanTreadmill(
        address, response=not args.write_no_response, log_raw=args.raw
    ) as tm:
        print(f"Connected to {address}. Ctrl-C to stop.\n")
        try:
            while True:
                t = await tm.poll(log_raw=args.raw)
                spd = "--" if t.speed is None else f"{t.speed:5.2f}"
                dist = "--" if t.distance is None else f"{t.distance:6.2f}"
                cal = "--" if t.calories is None else t.calories
                steps = "--" if t.steps is None else t.steps
                print(
                    f"[{t.status or '--':<16}] speed={spd} dist={dist} "
                    f"time={t.time_hms()} steps={steps} cal={cal} unit={t.unit or '--'}"
                )
                await asyncio.sleep(args.interval)
        except KeyboardInterrupt:
            print("\nStopping.")


def main():
    p = argparse.ArgumentParser(description="LifeSpan treadmill BLE client (read-only telemetry)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("scan", help="scan for the treadmill")
    sp.set_defaults(func=cmd_scan)

    mp = sub.add_parser("monitor", help="stream live telemetry")
    mp.add_argument("--address", help="BLE MAC address (from scan)")
    mp.add_argument("--interval", type=float, default=0.01, help="poll interval seconds")
    mp.add_argument("--raw", action="store_true", help="log raw request/response frames")
    mp.add_argument("--write-no-response", action="store_true",
                    help="use write-without-response if the default write errors")
    mp.set_defaults(func=cmd_monitor)

    args = p.parse_args()
    try:
        asyncio.run(args.func(args))
    except ProtocolError as e:
        print(f"Protocol error: {e}")
    except Exception as e:
        print(f"{type(e).__name__}: {e}")

if __name__ == "__main__":
    main()
