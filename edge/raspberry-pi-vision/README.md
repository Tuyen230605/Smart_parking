# Raspberry Pi 5: phát hiện xe ở làn vào, làn ra

Chương trình `pi-vision` chạy trên Pi. Camera nhìn hai làn: nửa trái khung hình là làn vào, nửa phải là làn ra. Khi có vật (biển số in, bàn tay, xe mô hình) che vào một làn đủ lâu, Pi đọc biển số rồi gửi một tin "có xe" kèm biển lên AWS IoT Core. Pi không tự mở cần. Đọc không được biển thì đám mây cấp biển số demo như cũ. Đám mây gửi lại danh sách xe để Pi hiện lên trang camera.

Ảnh chỉ xử lý trong bộ nhớ, không gửi lên mạng.

## Cách phát hiện xe

Mỗi giây chương trình xử lý 10 khung hình. Với từng làn:

1. Cắt vùng làn, thu nhỏ, chuyển sang ảnh xám, làm mờ nhẹ.
2. So với ảnh nền lúc làn trống (có bù chênh lệch độ sáng chung).
3. Nếu từ 8% diện tích làn trở lên khác nền trong 3 khung liên tiếp thì báo một lượt.
4. Làn phải trống 8 khung liên tiếp (và cách lượt trước ít nhất 3 giây) mới báo lượt tiếp theo. Vật nằm yên quá 15 giây được tính vào nền.

## Đọc biển số

Khi bước trên báo có vật, một luồng riêng đọc biển (`plate.py`), trang camera không bị đứng hình:

1. Chạy RapidOCR (model PP-OCR, onnxruntime, CPU) trên vùng làn ở 4 khung hình, cách nhau 0,15 giây. Mỗi lần khoảng 0,2 giây trên Pi 5. Khung làn chuyển màu xanh dương khi đang đọc.
2. Ghép các dòng chữ (để đọc được biển hai dòng), tìm chuỗi đúng mẫu biển ô tô: 2 số tỉnh, seri 1–2 chữ, 4–5 số (30A-123.45, 51K-1234, 30LD-123.45). Ký tự dễ nhầm được sửa theo vị trí: chỗ phải là số thì O→0, B→8, S→5…; chỗ seri thì 0→D, 8→B…
3. Lấy biển xuất hiện nhiều nhất. Độ tin cậy = điểm OCR trung bình × tỉ lệ số lần đọc đồng ý. Đám mây chỉ dùng biển khi độ tin cậy từ 0,85 trở lên.
4. Làn ra: so biển với danh sách xe trong bãi, cho sai 1 ký tự. Không khớp xe nào thì gửi như không đọc được, để đám mây chọn xe như cũ.

Mẹo demo: in biển chữ đen nền trắng, cỡ chữ to, giơ thẳng và giữ yên khoảng 2 giây. Chỉ đưa tay vào làn thì vẫn chạy như trước với biển demo. Log của Pi không ghi biển số. Tắt đọc biển: đặt `plate.enabled = false` trong `config.toml`.

## Các tệp

| Tệp | Nội dung |
|---|---|
| `main.py` | Vòng lặp chính |
| `presence.py` | Phát hiện vật bằng so ảnh nền |
| `plate.py` | Đọc biển số: OCR, chuẩn hóa theo mẫu biển VN, bầu chọn qua nhiều khung, so với xe trong bãi |
| `cars.py` | Giữ danh sách xe do đám mây gửi xuống để hiển thị |
| `camera.py` | Đọc ảnh từ camera Pi, webcam hoặc tệp ảnh. Không có camera thì vẫn chạy |
| `publisher.py` | Gửi, nhận tin nhắn MQTT |
| `preview.py` | Trang camera ở cổng 8000 |
| `settings.py` | Đọc `config.toml`, ghi đè bằng `config.local.toml` |
| `config.toml` | Vùng làn, độ nhạy, đọc biển, camera, MQTT |
| `test_presence.py`, `test_plate.py` | Kiểm thử: `python -m unittest test_presence test_plate` |
| `install-pi.sh` | Cài thư viện và dịch vụ `pi-vision` |

`config.local.toml` do `infra/aws/provision-devices.sh` sinh ra, chứa địa chỉ IoT Core và đường dẫn chứng chỉ. Tệp này không được commit.

## Cài đặt

Cách nhanh nhất, chạy trên laptop: `cd infra/aws && ./setup-pi.sh oi@<ip-pi>`. Script lấy mã nguồn, chép chứng chỉ, chạy `install-pi.sh` và bật dịch vụ.

Làm tay trên Pi:

```bash
git clone https://github.com/Tuyen230605/Smart_parking.git ~/Cloud-Course
cd ~/Cloud-Course/edge/raspberry-pi-vision
./install-pi.sh                 # cài thư viện, tạo dịch vụ pi-vision và bật luôn
journalctl -u pi-vision -f      # phải thấy "Đã kết nối MQTT"
```

Chứng chỉ được chép từ laptop bằng `infra/aws/copy-pi-certs.sh oi@<ip-pi>`. Dịch vụ tự chạy mỗi khi bật Pi.

## Trang camera

Mở `http://<ip-pi>:8000` trên máy cùng mạng với Pi. Trang có:

- Hình camera với hai khung làn: xám là trống, cam là đang thấy vật, xanh là đã báo lượt.
- Danh sách xe trong bãi, xe chờ vào, xe chờ ra (lấy từ đám mây).
- Nút *Thử xe VÀO*, *Thử xe RA*: gửi đúng loại tin như camera, dùng khi chưa đặt camera.
- Nút *Chụp lại nền*: bấm sau khi đổi góc camera (nhớ bỏ tay ra khỏi khung).

Nếu camera chưa cắm hoặc cáp lỏng, trang vẫn chạy và hiện dòng "không có hình".

## Chỉnh cho đúng sa bàn

1. Bấm lên ảnh để xem tọa độ, rồi sửa `lanes.ENTRY.roi` và `lanes.EXIT.roi` trong `config.toml` theo dạng `[x, y, rộng, cao]` (giá trị 0–1).
2. Tay nhỏ so với khung làn thì giảm `min_ratio`. Báo nhầm khi không có gì thì tăng `diff_threshold` hoặc `min_ratio`.
3. Sửa xong thì khởi động lại dịch vụ: `sudo systemctl restart pi-vision`.

## Thử trên laptop

```bash
pip install paho-mqtt opencv-python-headless numpy rapidocr onnxruntime
python -m unittest test_presence test_plate
python main.py --source 0 --dry-run   # dùng webcam, không gửi lên AWS, trang tại http://localhost:8000
```

## Sự cố

- Không có hình, log báo `Camera frontend has timed out`: tắt Pi, cắm lại cáp camera cho chặt. Pi 5 cần cáp 22 sang 15 chân, mặt có chân kim loại quay về phía cổng HDMI.
- Pi tự tắt sau vài phút: cáp camera lỏng hoặc nguồn yếu. Dùng nguồn 5 V/5 A.
- Kiểm tra Pi có thiếu điện không: `vcgencmd get_throttled` (kết quả `0x0` là ổn).
