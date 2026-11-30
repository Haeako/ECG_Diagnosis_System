"""Opt-in ESP BLE connection soak test; direct execution runs until Ctrl+C."""
import argparse
import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.gateway.edge_gateway import (
    COMMAND_UUID, DATA_UUID, PacketDecoder, ble_client_options, find_device,
)


async def hold_connection(name, duration=0, start=False):
    from bleak import BleakClient

    loop = asyncio.get_running_loop()
    disconnected = asyncio.Event()
    decoder = PacketDecoder()
    packets = samples = 0
    decode_errors = []

    def on_disconnect(_client):
        loop.call_soon_threadsafe(disconnected.set)

    def consume(payload):
        nonlocal packets, samples
        packets += 1
        try:
            message = decoder.decode(payload)
            samples += len(message.get("samples", []))
        except ValueError as error:
            if not decode_errors:
                decode_errors.append(str(error))

    def on_notification(_sender, payload):
        loop.call_soon_threadsafe(consume, bytes(payload))

    print(f"Scanning for {name}...", flush=True)
    device = await find_device(name)
    started = None
    try:
        async with BleakClient(
            device, disconnected_callback=on_disconnect, **ble_client_options()
        ) as client:
            assert client.is_connected, "BLE connection was not established"
            await client.start_notify(DATA_UUID, on_notification)
            try:
                if start:
                    await client.write_gatt_char(COMMAND_UUID, b"start", response=False)
                started = loop.time()
                print(f"Connected: {device.name} ({device.address}); Ctrl+C to stop", flush=True)
                while True:
                    elapsed = loop.time() - started
                    assert client.is_connected and not disconnected.is_set(), "ESP disconnected unexpectedly"
                    assert not decode_errors, f"Invalid BLE packet: {decode_errors}"
                    if duration > 0 and elapsed >= duration:
                        break
                    wait = min(5.0, duration - elapsed) if duration > 0 else 5.0
                    try:
                        await asyncio.wait_for(disconnected.wait(), timeout=wait)
                    except asyncio.TimeoutError:
                        pass
                    print(f"Connected={client.is_connected} elapsed={loop.time()-started:.1f}s "
                          f"packets={packets} samples={samples}", flush=True)
                if start:
                    assert samples > 0, "Start sent but no waveform samples received"
            finally:
                if start and client.is_connected:
                    try:
                        await asyncio.wait_for(
                            client.write_gatt_char(COMMAND_UUID, b"stop", response=False), 5
                        )
                    except Exception as error:
                        print(f"Could not send stop: {error}", flush=True)
    finally:
        elapsed = loop.time() - started if started is not None else 0
        print(f"Finished: elapsed={elapsed:.1f}s packets={packets} samples={samples}", flush=True)


@pytest.mark.skipif(os.getenv("ECG_BLE_HARDWARE") != "1", reason="Set ECG_BLE_HARDWARE=1 to use a real ESP")
def test_esp_ble_stays_connected():
    duration = float(os.getenv("ECG_BLE_DURATION", "30"))
    if duration < 0:
        raise ValueError("ECG_BLE_DURATION must be >= 0")
    asyncio.run(hold_connection(
        os.getenv("ECG_BLE_NAME", "ECG-Monitor"), duration,
        start=os.getenv("ECG_BLE_START") == "1",
    ))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="ECG-Monitor")
    parser.add_argument("--duration", type=float, default=0, help="Seconds; 0 holds until Ctrl+C")
    parser.add_argument("--start", action="store_true", help="Send start and require waveform samples")
    args = parser.parse_args()
    if args.duration < 0:
        parser.error("--duration must be >= 0")
    try:
        asyncio.run(hold_connection(args.name, args.duration, args.start))
    except KeyboardInterrupt:
        print("Stopped by user.")
