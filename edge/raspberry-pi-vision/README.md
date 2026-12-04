# Raspberry Pi 5: đọc biển số ở làn vào, làn ra

Chương trình `pi-vision` chạy trên Pi. Camera nhìn hai làn: nửa trái khung hình là làn vào, nửa phải là làn ra. Pi đọc biển số liên tục ở cả hai làn. Khi đọc chắc chắn được một biển, Pi gửi một tin "có xe" kèm biển lên AWS IoT Core. Pi không tự mở cần: mọi lượt chờ quản trị bấm Cho vào / Cho ra trên web. Không đọc được biển thì Pi không gửi gì. Đám mây gửi lại danh sách xe để Pi hiện lên trang camera.

Ảnh chỉ xử lý trong bộ nhớ, không gửi lên mạng.

## Cách đọc biển số

Camera chạy 10 khung hình/giây cho trang xem trước. Một luồng riêng (`plate.py`) đọc biển lần lượt từng làn trên khung mới nhất, mỗi lần khoảng 0,2 giây trên Pi 5:

1. Chạy RapidOCR (model PP-OCR, onnxruntime, CPU) trên vùng làn.
2. Ghép các dòng chữ (để đọc được biển hai dòng), tìm chuỗi đúng mẫu biển ô tô: 2 số tỉnh, seri 1–2 chữ, 4–5 số (30A-123.45, 51K-1234, 30LD-123.45). Ký tự dễ nhầm được sửa theo vị trí: chỗ phải là số thì O→0, B→8, S→5…; chỗ seri thì 0→D, 8→B…
3. Xác nhận: cùng một biển phải đọc được ít nhất 2 trong 3 lần gần nhất của làn đó, điểm OCR trung bình từ 0,85 trở lên (đám mây cũng chỉ nhận biển ≥ 0,85). Mỗi biển chỉ báo một lần; làn phải trống 4 lần đọc liên tiếp mới nhận lại.
4. Kiểm với danh sách xe trong bãi:
   - Làn vào: biển đã trong bãi hoặc đang chờ vào thì bỏ qua.
   - Làn ra: biển phải khớp một xe đang đỗ (cho sai 1 ký tự), không khớp thì bỏ qua.

Mẹo demo: in biển chữ đen nền trắng, cỡ chữ to (hoặc mở ảnh biển trên điện thoại, độ sáng cao), giơ thẳng, đủ sáng và giữ yên khoảng 2 giây. Log của Pi không ghi biển số.

## Các tệp

| Tệp | Nội dung |
|---|---|
| `main.py` | Vòng lặp chính |
| `plate.py` | Đọc biển số: OCR, chuẩn hóa theo mẫu biển VN, xác nhận qua nhiều lần đọc, so với xe trong bãi |
| `cars.py` | Giữ danh sách xe do đám mây gửi xuống để hiển thị |
| `camera.py` | Đọc ảnh từ camera Pi, webcam hoặc tệp ảnh, cắt vùng làn. Không có camera thì vẫn chạy |
| `publisher.py` | Gửi, nhận tin nhắn MQTT |
| `preview.py` | Trang camera ở cổng 8000 |
| `settings.py` | Đọc `config.toml`, ghi đè bằng `config.local.toml` |
| `config.toml` | Vùng làn, ngưỡng đọc biển, camera, MQTT |
| `test_plate.py` | Kiểm thử: `python -m unittest test_plate` |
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

- Hình camera với hai khung làn kèm biển vừa đọc và điểm OCR: xám là chưa thấy biển, cam là thấy biển nhưng chưa đủ chắc, xanh lá là đã báo lượt.
- Danh sách xe trong bãi, xe chờ vào, xe chờ ra (lấy từ đám mây).
- Ô nhập biển tay với nút *Xe VÀO*, *Xe RA*: gửi đúng loại tin như camera (độ tin cậy 1,0), dùng khi camera không đọc được.

Nếu camera chưa cắm hoặc cáp lỏng, trang vẫn chạy và hiện dòng "không có hình".

## Chỉnh cho đúng sa bàn

1. Bấm lên ảnh để xem tọa độ, rồi sửa `lanes.ENTRY.roi` và `lanes.EXIT.roi` trong `config.toml` theo dạng `[x, y, rộng, cao]` (giá trị 0–1).
2. Khung cam mãi không chuyển xanh: biển đọc được nhưng điểm thấp. Tăng ánh sáng, đưa biển gần hơn, hoặc giảm `plate.min_score` (đám mây vẫn cần ≥ 0,85, nên giảm dưới mức đó thì biển bị bỏ).
3. Sửa xong thì khởi động lại dịch vụ: `sudo systemctl restart pi-vision`.

## Thử trên laptop

```bash
pip install paho-mqtt opencv-python-headless numpy rapidocr onnxruntime
python -m unittest test_plate
python main.py --source 0 --dry-run   # dùng webcam, không gửi lên AWS, trang tại http://localhost:8000
```

## Sự cố

- Không có hình, log báo `Camera frontend has timed out`: tắt Pi, cắm lại cáp camera cho chặt. Pi 5 cần cáp 22 sang 15 chân, mặt có chân kim loại quay về phía cổng HDMI.
- Pi tự tắt sau vài phút: cáp camera lỏng hoặc nguồn yếu. Dùng nguồn 5 V/5 A.
- Kiểm tra Pi có thiếu điện không: `vcgencmd get_throttled` (kết quả `0x0` là ổn).
