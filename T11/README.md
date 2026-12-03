# Test 11: Phát MIT-DB và so sánh tín hiệu thu lại

## Mục tiêu và phép đo

Phát một đoạn MIT-BIH Arrhythmia Database (MIT-DB) qua ESP32 DAC → mạch giảm áp → đầu vào ECG trên breadboard → bộ thu ECG. So sánh tín hiệu thu lại với đúng đoạn dữ liệu đã phát để đánh giá độ trung thực của toàn chuỗi bằng **RMSE (mV)**. Đây là test dạng sóng, không đánh giá độ chính xác chẩn đoán.

- Reference chính: tín hiệu MIT-DB gốc, cùng record, channel và khoảng thời gian phát. RMSE này bao gồm sai số lượng tử DAC và sai số của chuỗi phần cứng.
- Reference phụ: các mã DAC trong `ecg.bin` quy đổi về mV, giúp tách ảnh hưởng lượng tử hóa khỏi sai số còn lại của chuỗi.
- Căn chỉnh độ trễ và đưa hai tín hiệu về cùng tần số lấy mẫu trước khi tính `RMSE = sqrt(mean((capture_mv - reference_mv)^2))`. Script thực hiện resample và căn chỉnh theo độ trễ nguyên mẫu ở 360 Hz; không sửa drift đồng hồ theo thời gian.
- Kết quả chính dùng gain/offset được hiệu chuẩn độc lập, giữ cố định giữa các lần đo. `--fit-map` chỉ là kết quả phụ về hình dạng vì tự khớp theo reference sẽ loại bỏ sai số gain/offset.

## Quy trình test và xử lý nhiễu breadboard

1. Bắt đầu với record `100`, channel `0`, đoạn 60 giây từ giây 30. Giữ nguyên đoạn phát, gain, nguồn và cách đi dây trong các lần so sánh. Kiểm tra `clipped_samples` trong `main/ecg.json` bằng 0; nếu khác 0, tăng span rồi chuẩn bị/nạp lại.
2. Hiệu chuẩn phép đổi đơn vị thu sang ECG mV bằng các mức/tín hiệu đã biết trong dải làm việc. Không dùng gain/offset tự fit trên đoạn test làm hệ số hiệu chuẩn chính.
3. Đo nền khi DAC giữ mức giữa và đầu vào vẫn nối qua cùng mạch giảm áp; giữ nguyên cấu hình thu. Ghi độ lệch chuẩn/RMS sau trừ trung bình để ước lượng nền nhiễu của chuỗi. Không dùng bản thu nền phẳng với `evaluate_ecg.py` vì script cần dạng sóng để căn chỉnh.
4. Thu cùng đoạn MIT-DB ít nhất 3 lần. Dùng dây ngắn, cố định tiếp xúc breadboard, nối mass có chủ đích và giảm diện tích vòng dây tín hiệu–mass. Ghi lại nguồn cấp và cấu hình dây để so sánh trước/sau khi sửa phần cứng.
5. Thu một đoạn liên tục nằm trong một vòng phát, tránh điểm nối cuối–đầu record. Ghi thời điểm bắt đầu tương đối với đoạn phát; nếu bắt đầu ở giây thứ 10 của đoạn đã chọn, dùng `--reference-start 10`. Script mặc định chỉ tìm độ trễ trong ±2 giây, không tự tìm vị trí bất kỳ trong cả record.
6. Tính RMSE trên dữ liệu thu giữ nguyên nhiễu, với mapping cố định. Kiểm tra đồ thị chồng tín hiệu, clipping, mất mẫu và lệch dần theo thời gian trước khi diễn giải chỉ số. Timestamp không đều/mất mẫu phải được xử lý hoặc chia đoạn rõ ràng, không xóa hàng rồi coi dữ liệu vẫn đều.

Nếu cần đánh giá hiệu quả lọc, báo cáo riêng RMSE trước/sau lọc, ghi rõ bộ lọc, dải tần và độ trễ. Chỉ so sánh trong cùng dải tần khi reference và capture được xử lý nhất quán; RMSE sau lọc không thay thế kết quả toàn chuỗi ban đầu. Script hiện chưa có tùy chọn lọc dạng sóng để tính RMSE; bộ lọc nội bộ chỉ phục vụ tìm đỉnh.

Chưa đặt ngưỡng pass/fail tùy ý: ghi RMSE từng lần, trung bình và khoảng min–max, cùng mức nhiễu nền; sau đó đối chiếu yêu cầu sai số của hệ thống. Không trừ trực tiếp RMS nhiễu nền khỏi RMSE.

## Lệnh chạy

Chạy PowerShell tại thư mục project. Ví dụ dùng MIT-DB đã tải về `D:\datasets\mitdb` với các file `100.hea`, `100.dat`, `100.atr`; thay đường dẫn và cổng COM theo máy.

```powershell
Set-Location D:\DOC\ECG_Diagnosis_System\T11\hardware_eval\Playback_DAC
python -m pip install -r requirements.txt -r requirements-eval.txt
python scripts/prepare_record.py D:/datasets/mitdb/100 --local --channel 0 --start 30 --seconds 60 --span-mv 10
python scripts/export_reference.py --local D:/datasets/mitdb/100
```

Trong ESP-IDF terminal, build và nạp board phát:

```powershell
idf.py set-target esp32
idf.py build
idf.py -p COM5 flash monitor
```

Thu tín hiệu bằng công cụ của bộ thu ECG, lưu `captures/100_run1.csv`. Các script ở đây chưa điều khiển bộ thu hoặc xuất CSV từ board. CSV cần header `time_s,signal`; `time_s` tính bằng giây, `signal` là giá trị thu trước quy đổi. Có thể dùng tên cột khác qua `--time-column` và `--signal-column`. Nếu không có timestamp, bỏ `--time-column` và dùng `--capture-fs` với tần số lấy mẫu thực tế.

Lệnh dưới dùng CSV đã quy đổi sẵn về ECG mV, vì vậy `--scale 1 --offset 0`. Nếu CSV còn ở ADC count hoặc volt, thay hai giá trị bằng hệ số hiệu chuẩn thực tế theo `capture_mv = signal * scale + offset`.

```powershell
python scripts/evaluate_ecg.py captures/100_run1.csv --time-column time_s --signal-column signal --scale 1 --offset 0 --reference main/ecg_reference.csv --reference-peaks main/ecg_rpeaks.csv --out results/100_run1_original
```

So sánh phụ với reference lượng tử hóa DAC, dùng cùng hệ số hiệu chuẩn:

```powershell
python scripts/evaluate_ecg.py captures/100_run1.csv --time-column time_s --scale 1 --offset 0 --reference-peaks main/ecg_rpeaks.csv --out results/100_run1_dac
```

Đánh giá phụ sau khi tự khớp gain/offset:

```powershell
python scripts/evaluate_ecg.py captures/100_run1.csv --time-column time_s --fit-map --reference main/ecg_reference.csv --reference-peaks main/ecg_rpeaks.csv --out results/100_run1_fitted
```

Lặp lại với `100_run2.csv`, `100_run3.csv` và thư mục kết quả tương ứng. Mỗi lần đổi đoạn/record phải tạo lại reference và nạp lại firmware; lưu kèm `ecg.json`, reference và bản thu để tránh đánh giá nhầm dữ liệu.

## Kết quả cần đọc

- `metrics.json`: `waveform.rmse_mv` là RMSE chính của lệnh vừa chạy; xem thêm MAE, bias, correlation và NRMSE theo biên độ đỉnh–đỉnh của reference. NRMSE giữa các record có thể khác do biên độ reference khác nhau.
- `comparison.png`: kiểm tra chồng dạng sóng và sai số; mặc định chỉ hiển thị 10 giây đầu, trong khi RMSE dùng toàn bộ phần giao nhau sau căn chỉnh. Dùng `--plot-seconds 60` để xem dài hơn.
- `aligned.csv`: từng mẫu reference, capture đã quy đổi và sai số để kiểm tra thêm.
- `beats.csv` và mục `r_peaks`: thông tin phụ về đỉnh/RR; detector của script là heuristic, không dùng các chỉ số này để kết luận độ chính xác chẩn đoán.

Ghi kèm RMSE: record/lead, đoạn phát, span, số mẫu clipping, tần số thu, gain/offset hiệu chuẩn, độ trễ căn chỉnh, thời lượng giao nhau, cấu hình lọc/nguồn/dây và các cảnh báo trong `metrics.json`. RMSE sau căn chỉnh không đại diện cho độ trễ tuyệt đối của hệ thống.
