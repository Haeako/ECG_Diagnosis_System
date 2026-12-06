# Playback DAC — ESP32-WROOM-32U

Project ESP-IDF 6.0.1. Firmware nằm trong `main/main.c`, dùng DAC GPIO25 với hai chế độ TEST_MEAN và PLAY_ONCE. Mặc định TEST_MEAN giữ code 128 liên tục để đo bias/nhiễu nền. Không cần Arduino hoặc PlatformIO.

## Chế độ đo bias hiện tại

Trong `idf.py menuconfig` → **T11 DAC output** → **Test mode: hold DAC midpoint continuously**:

- **Bật (mặc định): TEST_MEAN** — GPIO25 giữ code 128 liên tục ngay sau khởi tạo, không phát ECG và không nhúng `ecg.bin`. Đây là midpoint DAC, không phải trung bình của record. Điện áp lý tưởng khoảng 1,65 V; đo thực tế tại GPIO25.
- **Tắt: PLAY_ONCE** — giữ midpoint 10 giây, phát ECG một lần ở 360 Hz rồi giữ midpoint đến khi reset. Thiếu `main/ecg.bin` sẽ báo lỗi cấu hình, tránh nhầm với lượt phát thành công.

```powershell
idf.py menuconfig
idf.py build
idf.py -p COM18 flash monitor
```

Lựa chọn lưu trong `sdkconfig` với tên `CONFIG_ECG_DAC_MEAN_TEST`. Sau khi đổi chế độ cần build/flash lại. Cờ CMake cũ `ECG_DAC_IDLE_ONLY` đã bỏ; dùng menuconfig để tránh cache cũ ghi đè lựa chọn. Log khởi động báo `MODE=TEST_MEAN` hoặc `MODE=PLAY_ONCE`.

## Chuẩn bị và nạp

Quy trình T11 hiện tại dùng `python T11/eval.py prepare` và `capture` từ thư mục project; xem [hướng dẫn T11](../README.md). Dữ liệu từng record ở `T11/data/playback/RECORD`. Có thể build thủ công bằng `idf.py -DECG_RECORD_DIR=D:/DOC/ECG_Diagnosis_System/T11/data/playback/100 build`; chọn thư mục khác để đổi record. Cache `ECG_RECORD_DIR` giữ lựa chọn giữa các lần build, nên luôn chỉ định đường dẫn khi muốn đổi dữ liệu. Log khởi động có record, số mẫu, SHA256 binary; log tiến độ mỗi 180 giây được ghi ngoài callback lấy mẫu.

Các lệnh chuẩn bị trực tiếp trong `main` bên dưới là quy trình cũ; chỉ dùng nếu đã đặt lại `ECG_RECORD_DIR` về thư mục `main`.

Mở thư mục `Playback_DAC` bằng VS Code với ESP-IDF extension, hoặc mở ESP-IDF terminal tại thư mục này:

```powershell
python -m pip install -r requirements.txt
python ../scripts/prepare_record.py 100
idf.py set-target esp32
idf.py build
idf.py -p COM5 flash monitor
```

Thay COM5 bằng cổng board. Script xuất `main/ecg.bin` và `main/ecg.json`; CMake nhúng binary vào firmware. Đổi record bằng cách chạy prepare rồi build/flash lại. Nếu thêm hoặc xóa binary sau lần configure trước, chạy `idf.py reconfigure` trước build. Không cần upload filesystem.

```powershell
python ../scripts/prepare_record.py 200 --start 30 --seconds 60 --channel 0
python ../scripts/prepare_record.py D:/datasets/mitdb/100 --local
```

Chưa có `main/ecg.bin`: project vẫn build được nhưng GPIO25 chỉ giữ code 128, log báo chưa có dữ liệu; đây không phải tín hiệu MIT-BIH. Không kèm dữ liệu giả. Cấu hình flash mặc định 4 MB, một app partition không OTA; xác nhận flash thực tế trước khi nạp.

## Kết nối và mapping

GPIO25 -> đầu vào mạch giảm áp; GND ESP32 -> GND mạch. Cần sơ đồ mạch để chốt reference và xử lý DC offset ở đầu vào ECG.

`code = clip(round(127.5 + ECG_mV * 255 / span_mv), 0, 255)`

Mặc định `--span-mv 10`: -5..+5 mV -> code 0..255. Không normalize riêng từng record. Metadata ghi lead, start sample, span và số mẫu bị clipping. DAC lý tưởng 3.3 V có midpoint khoảng 1.65 V; để tái tạo biên độ ECG gốc với span 10 mV cần tỉ lệ giảm áp AC lý tưởng khoảng 1/330. Đo và hiệu chuẩn thực tế trước khi đánh giá.

DAC 8-bit tương đương khoảng 0.0392 mV ECG/code ở span 10. Timer task dùng deadline tuyệt đối, tránh drift do làm tròn chu kỳ; vẫn có jitter do scheduler, chưa phải DMA. Cần đo timing bằng oscilloscope. Khi kết thúc record, DAC trở về code 128 sau khi giữ mẫu cuối đủ một chu kỳ; muốn phát lại cần reset. Chưa xuất annotation hoặc trigger đồng bộ.

## Tham khảo

- MIT-BIH Arrhythmia Database, 360 Hz: https://physionet.org/content/mitdb/1.0.0/ (Moody & Mark, DOI 10.13026/C2F305).
- DAC driver: `C:/esp/v6.0.1/esp-idf/components/esp_driver_dac/include/driver/dac_oneshot.h`.

Nếu callback bị trễ tới mức lỡ deadline kế tiếp, firmware hủy lượt phát, giữ code 128 và báo lỗi; không phát dồn để bắt kịp. Lượt đo đó cần thu lại. Kết thúc bình thường log có max callback lateness. Đây là phát hiện lỗi timing, không loại bỏ jitter hoặc lệch clock giữa hai board.

Repo cha hiện ignore hardware_eval; cần điều chỉnh allowlist khi muốn track bằng Git.
