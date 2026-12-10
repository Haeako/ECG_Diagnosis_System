# T11 — phát DAC, thu BLE, đánh giá ECG

Dùng một entry point: **`python T11/eval.py`** tại thư mục project. Các script phân tích từng bản thu cũ được giữ để truy vết; quy trình hiện tại dùng lệnh bên dưới.

## Bộ dữ liệu

| Record | Vai trò | Lead | Thời lượng |
|---|---|---|---|
| 100 | Nhịp xoang, PAC/PVC đơn lẻ; đối chứng không AF | MLII, channel 0 | 650.000 mẫu / 360 Hz = 1.805,556 s |
| 202 | Chuyển tiếp nhịp xoang / AF / flutter | MLII, channel 0 | Như trên |
| 203 | AF / flutter / VT, tín hiệu khó và nhiễu | MLII, channel 0 | Như trên |
| 208 | PVC / fusion / trigeminy, đối chứng không AF | MLII, channel 0 | Như trên |

Nguồn: [MIT-BIH Arrhythmia Database 1.0.0](https://physionet.org/content/mitdb/1.0.0/). GT đọc trực tiếp annotation `.atr`. Beat `A` là PAC; GT AFib là rhythm `(AFIB`. `(AFL` là flutter, được tính âm tính trong bài toán AFib.

Cùng span **10 mV**, mapping `round(127.5 + ECG_mV × 255 / 10)`. Cả bốn bundle đã chuẩn bị có **0 mẫu clipping**. Metadata và SHA256 nằm trong `data/playback/RECORD/bundle.json` và `data/suite.json`.

## Chuẩn bị

```powershell
Set-Location D:\DOC\ECG_Diagnosis_System
python T11/eval.py prepare --download
```

Script tự dùng Python hiện có tại `.cache/deploy_split/server/server_size/.venv` nếu Python hiện tại thiếu thư viện. WFDB bổ sung hiện đặt riêng trong `T11/.eval_deps`. Không sửa môi trường web đang chạy. Máy khác cài `T11/requirements.txt` trong môi trường phân tích riêng; inference còn cần PyTorch/PyWavelets và frozen weights của deployment server.

## Thu tự động

Gateway đang chạy tại `http://127.0.0.1:8765`, board thu nối BLE và đang dừng thu. Đóng serial monitor **DAC COM18**. Chế độ DAC PLAY_ONCE (`CONFIG_ECG_DAC_MEAN_TEST` tắt).

```powershell
python T11/eval.py capture --dac-port COM18 --interval-seconds 180 --run-dir T11/captures/my_run
```

1. Reset và xác minh USB board có project `Playback_DAC` trước khi nạp.
2. Build từng bundle qua `ECG_RECORD_DIR`, không ghi đè dữ liệu trong `DAC_firmware/main`.
3. Nạp DAC, giữ bootloader; START bộ thu qua gateway, thu nền 12 giây, rồi reset DAC một lần.
4. DAC giữ midpoint 10 giây, phát toàn record đúng một lần, rồi giữ midpoint. Xác minh record, số mẫu và SHA256 qua serial. Serial ghi liên tục, tổng kết mỗi 180 giây (cho phép 120–300).
5. Thu thêm 15 giây sau thông báo hoàn tất, STOP, xuất CSV và đánh giá trước khi chuyển record.

Bốn bản mất khoảng hai giờ, cộng build/nạp/đánh giá. Không sửa firmware board thu. Khi BLE ngắt, mất mẫu, DAC reset/abort hay sai hash, run dừng và giữ log.

`run.json` ghi PID, phase, session và serial gần nhất. Mỗi record có `serial.log`, `checks.jsonl`, `build.log`, `flash.log`, `evaluation.log`. Kiểm tra tiến trình thực còn sống trước khi tiếp tục phiên; không chạy trùng theo file trạng thái cũ. Mỗi run dùng thư mục mới. Packet gốc vẫn nằm trong SQLite của gateway; CSV xuất sau STOP.

## Đánh giá CSV

```powershell
python T11/eval.py evaluate T11/202.csv --record 202 --out T11/results/my_202
python T11/eval.py evaluate CAPTURE.csv --record 203 --out T11/results/my_203 --segment-seconds 60
```

CSV gateway chứa waveform/event, cột `type,timestamp_ms,value,flags,...,af_valid`. Timestamp phải đều 1/360 s; file mất mẫu bị từ chối. Validity theo bit 6 hiện diện, bit 5 hợp lệ; CSV cũ không truyền validity giữ unknown.

Mặc định chạy frozen model và threshold deployment, không huấn luyện/tuning theo GT. `--models none` chỉ tính waveform/RR, AF server unavailable. Cache kiểm tra hash dữ liệu/model/mã nguồn/cửa sổ.

## Chỉ số

- **Một RMSE (mV):** khớp gain/offset một lần cho cả record, căn chỉnh độ trễ và bù drift tuyến tính hai clock, tính trên mẫu thực sự chồng lấp, không lọc thêm. Đây là RMSE hình dạng, loại bỏ sai số gain/offset vì chưa có hiệu chuẩn ADC → ECG mV độc lập. Không ngoại suy đầu/cuối thiếu. Có hiệu chuẩn thì dùng `--scale SCALE --offset OFFSET`.
- **F1 AFib / recall AFib:** server chạy cửa sổ 10 giây ở lưới mẫu thu nguyên bản; GT dương nếu có bất kỳ `(AFIB` trong cửa sổ, loại unknown. Không GT AF và không dự đoán AF thì F1/recall N/A, không phải 100%. AF raw/confirmed của board báo riêng cùng validity unavailable.
- **F1 RR:** R từ BLE ghép một-một với GT, tối đa ±50 ms. Khoảng RR đúng khi cả hai đầu mút ghép đúng và hai đỉnh phát hiện liền nhau. `F1 = 2 × TP_RR / (GT_RR + detected_RR)`. Không nội suy đỉnh hụt. Có thêm recall đỉnh R, số hụt/thừa và sai số RR.
- **SQI và abnormal** báo riêng; AF/bệnh khác không tự động làm SQI xấu. `ABNORMAL ECG` là đầu ra thăm dò của mô hình, không thay GT bệnh.

Output: `report.html`, `report.zip`, `metrics.json`, `summary.csv`, `windows_10s.csv`, `peak_matching.csv`, `rr_matching.csv`, `aligned.csv`, `alignment_minute.csv`, `overview.svg` và SVG 30/60 giây đủ mẫu. Vàng: GT AF/beat bất thường; vàng gạch: flutter; đỏ phía trên: AF mô hình; vòng đen: R hụt. Thu tự động có báo cáo tổng, AF/RR pooled theo TP/FN/FP, RMSE gộp theo số mẫu.

## Kiểm thử và đo nền

```powershell
python -m unittest discover -s T11/tests -p test_eval.py -v
```

Test kiểm tra validity, N/A, mất mẫu, F1 RR, overlap không ngoại suy và bundle so với WFDB gốc. Dùng môi trường có đủ requirements.

Đo nền: bật TEST_MEAN trong `idf.py menuconfig` → T11 DAC output và build/flash lại; DAC giữ code 128. Có thể bỏ 2 giây quá độ đầu, tính RMS sau trừ mean. Không dùng evaluator căn chỉnh record cho nền phẳng. Giữ cùng dây/nguồn/bias khi so sánh. Xem [firmware DAC](DAC_firmware/README.md).

M?c ??nh tolerance gh?p GT l? ?150 ms; d?ng `--tolerance-ms 50` ?? ch?m ch?t h?n. ??y l? c?u h?nh evaluator, kh?ng ph?i firmware. C?c b?o c?o l?ch s? gi? nguy?n ng??ng ?? ghi trong metrics.json.

## AAMI EC13 playback preparation

```powershell
python T11/eval.py prepare --dataset aami-ec13 --span-mv 10
```

Original, checksum-verified 720 Hz WFDB files: `T11/data/aami-ec13`.
Prepared 360 Hz DAC bundles: `T11/data/playback/aami*`.
Manifest: `T11/data/aami-ec13-suite.json`.

All ten records are kept in full. The 30-second triangle prefix of `aami4*` remains intact. The website description conflicts with the downloaded headers: the .hea comments and gains specify `_d` as 2x and `_h` as 0.5x. Playback follows the original WFDB physical mV values, without swapping or renormalizing records. A common fixed span preserves these amplitude differences. The 720-to-360 Hz conversion uses an anti-alias polyphase FIR; reference.npy/CSV contain the exact resampled physical waveform before 8-bit quantization.

To play one prepared record, in an ESP-IDF terminal:

```powershell
Set-Location D:\DOC\ECG_Diagnosis_System\T11\DAC_firmware
idf.py -DECG_RECORD_DIR=D:/DOC/ECG_Diagnosis_System/T11/data/playback/aami3a build
idf.py -p COM18 flash
```

Select PLAY_ONCE (disable TEST_MEAN) before building. Reset waits 10 seconds, plays once, then holds midpoint. These commands are manual; preparation does not flash or start acquisition.

No official beat/rhythm annotation files are distributed with this collection. The annotated MITDB AF/RR evaluator intentionally refuses these bundles; do not present invented F1 or infer AF-negative GT from synthetic waveform names. A waveform-only capture analysis can compare against the prepared reference. Resampled 8-bit DAC testing does not establish compliance with the EC13 standard.

Source and waveform caveats: https://physionet.org/content/aami-ec13/1.0.0/
