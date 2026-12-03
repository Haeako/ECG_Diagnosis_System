# Playback DAC — ESP32-WROOM-32U

Project ESP-IDF 6.0.1. Firmware nằm trong `main/main.c`, dùng DAC GPIO25 và phát lặp một lead MIT-BIH ở 360 Hz. Không cần Arduino hoặc PlatformIO.

## Chuẩn bị và nạp

Mở thư mục `Playback_DAC` bằng VS Code với ESP-IDF extension, hoặc mở ESP-IDF terminal tại thư mục này:

```powershell
python -m pip install -r requirements.txt
python scripts/prepare_record.py 100
idf.py set-target esp32
idf.py build
idf.py -p COM5 flash monitor
```

Thay COM5 bằng cổng board. Script xuất `main/ecg.bin` và `main/ecg.json`; CMake nhúng binary vào firmware. Đổi record bằng cách chạy prepare rồi build/flash lại. Nếu thêm hoặc xóa binary sau lần configure trước, chạy `idf.py reconfigure` trước build. Không cần upload filesystem.

```powershell
python scripts/prepare_record.py 200 --start 30 --seconds 60 --channel 0
python scripts/prepare_record.py D:/datasets/mitdb/100 --local
```

Chưa có `main/ecg.bin`: project vẫn build được nhưng GPIO25 chỉ giữ code 128, log báo chưa có dữ liệu; đây không phải tín hiệu MIT-BIH. Không kèm dữ liệu giả. Cấu hình flash mặc định 4 MB, một app partition không OTA; xác nhận flash thực tế trước khi nạp.

## Kết nối và mapping

GPIO25 -> đầu vào mạch giảm áp; GND ESP32 -> GND mạch. Cần sơ đồ mạch để chốt reference và xử lý DC offset ở đầu vào ECG.

`code = clip(round(127.5 + ECG_mV * 255 / span_mv), 0, 255)`

Mặc định `--span-mv 10`: -5..+5 mV -> code 0..255. Không normalize riêng từng record. Metadata ghi lead, start sample, span và số mẫu bị clipping. DAC lý tưởng 3.3 V có midpoint khoảng 1.65 V; để tái tạo biên độ ECG gốc với span 10 mV cần tỉ lệ giảm áp AC lý tưởng khoảng 1/330. Đo và hiệu chuẩn thực tế trước khi đánh giá.

DAC 8-bit tương đương khoảng 0.0392 mV ECG/code ở span 10. Timer task dùng deadline tuyệt đối, tránh drift do làm tròn chu kỳ; vẫn có jitter do scheduler, chưa phải DMA. Cần đo timing bằng oscilloscope. Chỗ nối cuối record về đầu có thể gián đoạn. Chưa xuất annotation hoặc trigger đồng bộ.

## Tham khảo

- MIT-BIH Arrhythmia Database, 360 Hz: https://physionet.org/content/mitdb/1.0.0/ (Moody & Mark, DOI 10.13026/C2F305).
- DAC driver: `C:/esp/v6.0.1/esp-idf/components/esp_driver_dac/include/driver/dac_oneshot.h`.

Repo cha hiện ignore hardware_eval; cần điều chỉnh allowlist khi muốn track bằng Git.
