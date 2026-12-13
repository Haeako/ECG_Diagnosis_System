"""Minimal BLE/SQLite gateway for the ECG edge-first prototype."""
from __future__ import annotations

import argparse
import asyncio
import sqlite3
import struct
import sys
from datetime import datetime
from pathlib import Path

DATA_UUID = "7b9a0002-6e6f-4e69-8d65-636700000001"
COMMAND_UUID = "7b9a0003-6e6f-4e69-8d65-636700000001"
BATCH_V2 = struct.Struct("<BBBBII4h")
BATCH = struct.Struct("<BBBBHI5h")
EVENT = struct.Struct("<BBBBIHHBBHHH")
BATTERY = struct.Struct("<BBBBIHBB8s")

FLAG_R_PEAK = 1 << 0
FLAG_AF_RAW = 1 << 1
FLAG_AF_CONFIRMED = 1 << 2
FLAG_AF_NEW = 1 << 3
FLAG_BAD_SQI = 1 << 4
FLAG_AF_VALID = 1 << 5
FLAG_AF_VALIDITY_PRESENT = 1 << 6
SERVICE_UUID = "7b9a0001-6e6f-4e69-8d65-636700000001"


class PacketDecoder:
    """BLE v1/v2/v4 waveform and v1/v5 event decoder.

    R-peak time is retrospective. AF validity is explicit only when bit 6
    is present; older firmware remains unknown, never inferred from a zero.
    """

    def __init__(self):
        self.sequence = None
        self.anchor = None
        self.last_wave = None
        self.next_sample_index = None

    def timestamp(self, raw):
        if self.anchor is None:
            return raw
        return self.anchor + ((raw - (self.anchor & 0xFFFFFFFF) + 2**31) % 2**32 - 2**31)

    def decode_many(self, payload):
        """Expand the firmware's indication bundles into atomic API events."""
        if payload[:2] != b"\x05\x02":
            return [self.decode(payload)]
        if not 24 <= len(payload) <= 8 * 24 or len(payload) % 24:
            raise ValueError("Invalid bundled microsecond events")
        state = self.__dict__.copy()
        try:
            messages = []
            for start in range(0, len(payload), 24):
                item = payload[start:start + 24]
                if item[:2] != b"\x05\x02":
                    raise ValueError("Mixed records in microsecond event bundle")
                messages.append(self.decode(item))
            return messages
        except ValueError:
            self.__dict__.update(state)
            raise

    def decode(self, payload):
        if payload[:2]==b"\x05\x02":
            if len(payload)!=24:raise ValueError("Invalid microsecond event")
            stamp=struct.unpack_from("<Q",payload,4)[0]
            legacy=bytes([1])+payload[1:4]+struct.pack("<I",((stamp+500)//1000)&0xffffffff)+payload[12:]
            result=self.decode(legacy)
            result['t']=stamp/1000;result['t_us']=stamp
            result['ble_version']=5
            result['timestamp_kind']='scheduled_sample_grid_us' if result['r_peak'] else 'adc_call_begin_us'
            return result
        if payload[:2]==b"\x04\x01":
            if len(payload)<16: raise ValueError("Truncated timed waveform")
            _,_,count,flags,index,start_us=struct.unpack_from("<BBBBIQ",payload)
            if flags!=1 or not 1<=count<=96 or len(payload)!=16+2*count: raise ValueError("Invalid timed waveform")
            gap=0 if self.next_sample_index is None else index-self.next_sample_index
            if gap<0: raise ValueError("Duplicate/out-of-order sample index")
            values=struct.unpack_from("<"+"h"*count,payload,16)
            origin=((index+1)*1000000)//360
            times=[start_us+((index+i+1)*1000000)//360-origin for i in range(count)]
            if self.last_wave is not None and start_us/1000<=self.last_wave: raise ValueError("Device clock moved backwards")
            self.next_sample_index=index+count;self.last_wave=start_us/1000
            self.anchor=max(self.anchor if self.anchor is not None else 0,times[-1]//1000)
            return {"type":"waveform","sequence":index,"sample_index":index,"period_ms":1000/360,
                    "missing_packets":0,"missing_samples":gap,"timestamp_kind":"scheduled_sample_grid_us",
                    "sample_rate_hz":360,"amplitude_unit":"adc_counts","amplitude_calibrated":False,"af_model_normalization_divisor":200,
                    "samples":[{"t":t/1000,"scheduled_us":t,"v":v} for t,v in zip(times,values)]}
        if payload[:2] == b"\x02\x01":
            if len(payload)<12:
                raise ValueError("Truncated BLE v2 waveform")
            _, _, count, reserved, index, raw = struct.unpack_from("<BBBBII",payload)
            required=12+2*count
            if not 1 <= count <= 32 or reserved or len(payload)<required or len(payload) not in (20,required):
                raise ValueError("Invalid BLE v2 waveform")
            values=struct.unpack_from("<"+"h"*count,payload,12)
            # v2 deployment profile: 360 Hz request, 1 MHz GPTimer rounded up.
            period = 2.778
            gap = 0 if self.next_sample_index is None else index - self.next_sample_index
            if gap < 0:
                raise ValueError("Duplicate/out-of-order sample index; reset decoder per session")
            first = self.timestamp(raw)
            if self.last_wave is not None and first <= self.last_wave:
                raise ValueError("Device clock moved backwards")
            self.next_sample_index = index + count
            self.last_wave = first
            self.anchor = max(self.anchor if self.anchor is not None else first, first)
            return {"type":"waveform", "sequence":index, "period_ms":period,
                    "missing_packets":0, "missing_samples":gap, "sample_index":index,
                    "samples":[{"t":first+i*period,"v":v} for i,v in enumerate(values[:count])]}
        if len(payload) != 20 or payload[0] != 1:
            raise ValueError("Expected 20-byte BLE v1 packet")
        if payload[1] == 1:
            _, _, count, period, seq, raw, *values = BATCH.unpack(payload)
            if not 1 <= count <= 5 or period != 10:
                raise ValueError("Invalid BLE v1 count or sample period")
            delta = 1 if self.sequence is None else (seq - self.sequence) & 0xFFFF
            if delta == 0 or delta >= 0x8000:
                raise ValueError("Duplicate or out-of-order waveform sequence")
            first = self.timestamp(raw)
            if self.last_wave is not None and first <= self.last_wave:
                raise ValueError("Device clock moved backwards; reconnect to start a new epoch")
            self.sequence = seq
            self.last_wave = first
            end = first + (count - 1) * period
            self.anchor = max(self.anchor if self.anchor is not None else end, end)
            return {"type": "waveform", "sequence": seq, "period_ms": period,
                    "missing_packets": delta - 1,
                    "samples": [{"t": first + i * period, "v": value}
                                for i, value in enumerate(values[:count])]}
        if payload[1] == 2:
            (_, _, flags, rules, raw, bpm, rr, score, status,
             probability, af_score, event_id) = EVENT.unpack(payload)
            if (flags & ~127 or rules & ~63 or status not in (0, 1, 2)
                    or flags & FLAG_AF_VALID and not flags & FLAG_AF_VALIDITY_PRESENT):
                raise ValueError("Invalid event flags, rules or SQI status")
            if score not in range(101) and score != 255 or probability > 10000:
                raise ValueError("Invalid SQI score or AF probability")
            timestamp = self.timestamp(raw)
            self.anchor = max(self.anchor if self.anchor is not None else timestamp, timestamp)
            usable = status == 1 and not flags & FLAG_BAD_SQI and score != 255
            server_only_sqi = status == 2 and score == 255 and rules == 0 and not flags & FLAG_BAD_SQI
            bpm_available = usable or server_only_sqi
            af_valid = bool(flags & FLAG_AF_VALID) if flags & FLAG_AF_VALIDITY_PRESENT else None
            # SQI describes waveform quality; it must not gate AF inference.
            af = ("insufficient" if af_valid is False else
                  "suspected" if flags & (FLAG_AF_CONFIRMED | FLAG_AF_NEW) else
                  "raw-positive" if flags & FLAG_AF_RAW else
                  "negative" if af_valid is True else "unknown")
            return {"type": "event", "t": timestamp, "flags": flags,
                    "ble_version": 1,
                    "r_peak": bool(flags & FLAG_R_PEAK), "bpm_raw": bpm, "rr_raw": rr,
                    "bpm": bpm if bpm_available and bpm else None,
                    "rr_ms": rr if bpm_available and rr else None,
                    "sqi_score": None if score == 255 else score, "sqi_status": status,
                    "sqi_rule_mask": rules, "sqi_source": "server" if server_only_sqi else "legacy_device",
                    "device_sqi_available": status in (0,1) and score != 255,
                    "af_probability_raw": probability / 10000,
                    "af_valid": af_valid, "af_score": af_score, "af_event_id": event_id,
                    "af": af}
        if payload[1] == 3:
            _, _, flags, reserved, raw, millivolts, percent, charging, tail = BATTERY.unpack(payload)
            valid = bool(flags & 1)
            if flags & ~3 or reserved or tail != bytes(8) or charging != 255:
                raise ValueError("Invalid battery flags or reserved fields")
            if valid:
                if not 2800 <= millivolts <= 4350 or percent > 100:
                    raise ValueError("Invalid battery voltage or percentage")
            elif flags or millivolts or percent != 255:
                raise ValueError("Invalid unavailable battery representation")
            # Battery does not alter ECG sequence or the waveform/event clock anchor.
            return {"type": "battery", "t": self.timestamp(raw), "valid": valid,
                    "millivolts": millivolts if valid else None,
                    "percent": percent if valid else None, "low": bool(flags & 2),
                    "charging": None, "estimated": True}
        raise ValueError("Unknown BLE packet type")


def open_database(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(path)
    database.execute("PRAGMA journal_mode=WAL")
    database.execute(
        """CREATE TABLE IF NOT EXISTS ecg_samples(
        received_utc TEXT, sequence INTEGER, timestamp_ms INTEGER,
        sample_value INTEGER, packet_gap INTEGER)"""
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS events(
        received_utc TEXT, timestamp_ms INTEGER, flags INTEGER,
        bpm INTEGER, rr_ms INTEGER, sqi_score INTEGER, sqi_status INTEGER,
        sqi_rule_mask INTEGER, af_probability REAL, af_score INTEGER,
        af_event_id INTEGER)"""
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS battery_samples(
        received_utc TEXT, timestamp_ms INTEGER, millivolts INTEGER,
        percent INTEGER, valid INTEGER, low INTEGER)"""
    )
    database.commit()
    return database


async def find_device(name: str):
    from bleak import BleakScanner
    device = await BleakScanner.find_device_by_filter(
        lambda candidate, adv: candidate.name == name or adv.local_name == name,
        timeout=10.0,
    )
    if device is None:
        raise RuntimeError(f"BLE device {name!r} not found")
    return device


def ble_client_options():
    """Preserve the existing Windows connection/cache policy for both entrypoints."""
    return ({"winrt": {"address_type": "public", "use_cached_services": False}}
            if sys.platform == "win32" else {})


async def run(args) -> None:
    from bleak import BleakClient
    database = open_database(args.database)
    initial_samples = database.execute(
        "SELECT COUNT(*) FROM ecg_samples"
    ).fetchone()[0]
    initial_events = database.execute(
        "SELECT COUNT(*) FROM events"
    ).fetchone()[0]
    decoder = PacketDecoder()
    packet_gaps = 0
    connected = False

    def notification(_sender, payload: bytearray) -> None:
        nonlocal packet_gaps
        try:
            messages = decoder.decode_many(payload)
        except ValueError as error:
            print(f"Ignored packet: {error}")
            return
        for message in messages:
            received = datetime.utcnow().isoformat(timespec="milliseconds") + "Z"
            if message["type"] == "waveform":
                packet_gaps += message["missing_packets"]
                database.executemany(
                    "INSERT INTO ecg_samples VALUES(?,?,?,?,?)",
                    [(received, message["sequence"], item["t"], item["v"],
                      message["missing_packets"]) for item in message["samples"]],
                )
            elif message["type"] == "battery":
                database.execute("INSERT INTO battery_samples VALUES(?,?,?,?,?,?)",
                                 (received, message["t"], message["millivolts"], message["percent"],
                                  message["valid"], message["low"]))
            else:
                database.execute(
                    "INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (received, message["t"], message["flags"], message["bpm_raw"],
                     message["rr_raw"], message["sqi_score"] if message["sqi_score"] is not None else 255,
                     message["sqi_status"], message["sqi_rule_mask"],
                     message["af_probability_raw"], message["af_score"], message["af_event_id"]),
                )
                flags = message["flags"]
                if flags & FLAG_AF_NEW:
                    print(f"AF_SUSPECTED event={message['af_event_id']} p={message['af_probability_raw']:.3f} bpm={message['bpm_raw']}")
                elif flags & FLAG_BAD_SQI:
                    print(f"BAD_SQI score={message['sqi_score']} rules=0x{message['sqi_rule_mask']:02x}")
                elif flags & FLAG_AF_CONFIRMED:
                    print(f"AF_ACTIVE event={message['af_event_id']} p={message['af_probability_raw']:.3f}")
        database.commit()

    try:
        device = await find_device(args.name)
        print(f"Discovered {device.name} ({device.address})", flush=True)
        client_options = ble_client_options()
        async with BleakClient(device, **client_options) as client:
            connected = True
            print(f"Connected to {device.name} ({device.address})", flush=True)
            await client.start_notify(DATA_UUID, notification)
            if args.start:
                await client.write_gatt_char(COMMAND_UUID, b"start", response=False)
                print("Sent BLE start command", flush=True)
            else:
                print("Waiting for GPIO0; device remains IDLE until pressed", flush=True)
            started = asyncio.get_running_loop().time()
            while client.is_connected:
                if args.duration > 0 and (
                    asyncio.get_running_loop().time() - started
                ) >= args.duration:
                    break
                await asyncio.sleep(1.0)
    finally:
        database.commit()
        final_samples = database.execute(
            "SELECT COUNT(*) FROM ecg_samples"
        ).fetchone()[0]
        final_events = database.execute(
            "SELECT COUNT(*) FROM events"
        ).fetchone()[0]
        database.close()
        added_samples = final_samples - initial_samples
        added_events = final_events - initial_events
        print(
            f"Session summary: samples={added_samples} events={added_events} "
            f"packet_gaps={packet_gaps} database={args.database}",
            flush=True,
        )
        if connected and added_samples == 0 and not args.start:
            print(
                "No samples received. If GATT connected, press GPIO0 while "
                "the gateway is running or rerun with --start.",
                flush=True,
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="ECG-Monitor")
    parser.add_argument("--database", type=Path, default=Path("runtime/ecg-live.sqlite3"))
    parser.add_argument("--start", action="store_true",
                        help="send the start command after connecting")
    parser.add_argument("--duration", type=float, default=0.0,
                        help="disconnect after N seconds (0 keeps running)")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--serve", action="store_true", help="run local HTTP/WebSocket API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--mock", action="store_true", help="deterministic simulated BLE adapter")
    parser.add_argument("--origin", action="append", help="allowed browser origin (repeatable)")
    args = parser.parse_args()
    if args.self_test:
        assert BATCH.size == 20 and EVENT.size == 20
        batch = BATCH.pack(1, 1, 5, 10, 7, 1000, 1, 2, 3, 4, 5)
        event = EVENT.pack(1, 2, FLAG_AF_NEW, 15, 2000, 75, 800,
                           90, 1, 8765, 15000, 3)
        assert BATCH.unpack(batch)[4:6] == (7, 1000)
        assert EVENT.unpack(event)[2] == FLAG_AF_NEW
        print("PASS BLE protocol v1: batch=20 event=20")
        return
    if args.serve:
        import uvicorn
        from src.gateway.live_gateway import create_app
        uvicorn.run(create_app(args.database, mock=args.mock, origins=args.origin),
                    host=args.host, port=args.port)
        return
    try:
        asyncio.run(run(args))
    except Exception as error:
        raise SystemExit(
            f"BLE gateway failed: {type(error).__name__}: {error}"
        ) from None


if __name__ == "__main__":
    main()
