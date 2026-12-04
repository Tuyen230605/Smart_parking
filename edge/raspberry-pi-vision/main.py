"""Vòng lặp pi-01: camera → có vật trong làn → đọc biển số (nếu có) → `vehicle_detected`.

Giơ biển số in vào khung ENTRY = một xe vào, khung EXIT = một xe ra. Khi thấy vật, Pi OCR vài frame
(plate.py) rồi gửi biển đọc được kèm độ tin cậy. Đọc không được (hoặc chỉ đưa tay) thì gửi plate_text=null:
đám mây cấp biển demo (11111, 22222…) như trước. Mọi lượt vẫn chờ quản trị bấm Cho vào/Cho ra trên web.

    python main.py                                  # chạy theo config.toml
    python main.py --source 0 --dry-run             # webcam laptop, không gửi MQTT
"""
import argparse
import logging
import signal
import threading
import time

import cv2
import numpy as np

from camera import open_camera
from cars import LotView
from plate import PlateReader, match_in_lot, vote
from presence import LanePresence, PresenceConfig, crop, roi_to_pixels
from preview import PreviewServer
from publisher import Publisher
from settings import load_config

log = logging.getLogger("pi-vision")
# Backend chỉ nhận ENTRY+GREEN và EXIT+RED (hợp đồng MQTT v1) — giữ nguyên để không phải đổi backend.
LANE_COLOR = {"ENTRY": "GREEN", "EXIT": "RED"}
BOX_COLORS = {"TRONG": (200, 200, 200), "THAY VAT": (0, 200, 255), "DOC BIEN": (255, 120, 0), "DA BAO": (0, 200, 0)}


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default="config.toml")
    p.add_argument("--source", help="ghi đè camera.source (ảnh/video/webcam)")
    p.add_argument("--dry-run", action="store_true", help="không kết nối MQTT, chỉ in message")
    p.add_argument("--no-preview", action="store_true")
    p.add_argument("--max-frames", type=int, default=0, help="dừng sau N frame (dùng khi thử)")
    return p.parse_args()


def annotate(frame, lanes, detectors, lot, last_event, reading=()):
    out = frame.copy()
    h, w = out.shape[:2]
    thickness = max(2, w // 500)
    scale = w / 1600
    for lane_id, lane in lanes.items():
        det = detectors[lane_id]
        state = "DOC BIEN" if lane_id in reading else det.state
        p0, p1 = roi_to_pixels(lane["roi"], w, h)
        cv2.rectangle(out, p0, p1, BOX_COLORS[state], thickness)
        label = f"{lane_id} {state} {det.ratio:.0%}"
        cv2.putText(out, label, (p0[0] + 10, p0[1] + 50), cv2.FONT_HERSHEY_SIMPLEX, scale * 1.2, (255, 255, 255),
                    thickness)
    cv2.putText(out, lot.summary(), (10, h - 70), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 0), thickness)
    if last_event:
        cv2.putText(out, last_event, (10, h - 20), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 255, 255), thickness)
    return out


def main():
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config(args.config)
    if args.source:
        cfg["camera"]["source"] = args.source

    lanes = cfg["lanes"]
    presence_cfg = PresenceConfig(**cfg.get("presence", {}))
    detectors = {lane_id: LanePresence(lane_id, presence_cfg) for lane_id in lanes}
    lot = LotView()
    publisher = Publisher(cfg["device"], cfg["mqtt"], dry_run=args.dry_run, on_lot=lot.update)
    camera = open_camera(cfg["camera"])
    events_lock = threading.Lock()
    last_event = ""
    plate_cfg = {"enabled": True, "attempts": 4, "interval_s": 0.15, **cfg.get("plate", {})}
    reader = PlateReader() if plate_cfg["enabled"] else None
    if reader and not reader.available:
        reader = None
    latest = {"frame": None}   # frame mới nhất cho luồng đọc biển
    reading = set()            # làn đang đọc biển (không nhận lượt mới của làn đó)

    def fire(lane_id, plate=None, confidence=0.0):
        """Báo có xe ở làn. Gọi từ vòng camera, luồng đọc biển hoặc nút trên trang preview."""
        nonlocal last_event
        with events_lock:
            publisher.vehicle_detected(lane_id, LANE_COLOR[lane_id], plate, confidence)
            lane = "VAO" if lane_id == "ENTRY" else "RA"
            seen = f"bien {plate} ({confidence:.0%})" if plate else "khong doc duoc bien"
            msg = f"Thay xe o lan {lane}, {seen} - cho quan tri cho phep tren web"
            # Log không ghi biển số (dữ liệu cá nhân); biển chỉ hiện trên trang camera và gửi lên đám mây.
            log.info("Báo xe làn %s, %s", lane_id, f"có biển ({confidence:.2f})" if plate else "không biển")
            last_event = msg
            return msg

    def read_plate_and_fire(lane_id):
        """Chạy trong luồng riêng: OCR vài frame, bầu chọn, rồi báo lượt xe."""
        try:
            readings = []
            for _ in range(plate_cfg["attempts"]):
                frame = latest["frame"]
                if frame is not None:
                    readings.append(reader.read(crop(frame, lanes[lane_id]["roi"])))
                time.sleep(plate_cfg["interval_s"])
            plate, confidence = vote(readings)
            log.info("Làn %s: đọc được %d/%d lần, độ tin cậy %.2f", lane_id,
                     sum(1 for r in readings if r[0]), len(readings), confidence)
            if lane_id == "EXIT" and plate:
                # Biển phải khớp một xe trong bãi (cho sai 1 ký tự); không khớp thì để đám mây chọn xe như cũ.
                matched = match_in_lot(plate, lot.snapshot()["in_lot"])
                plate, confidence = (matched, max(confidence, 0.9)) if matched else (None, 0.0)
            fire(lane_id, plate, confidence)
        except Exception:  # noqa: BLE001 — lỗi OCR không được làm mất lượt xe
            log.exception("Đọc biển lỗi, báo lượt không biển")
            fire(lane_id)
        finally:
            reading.discard(lane_id)

    def on_vehicle(lane_id):
        if reader is None:
            fire(lane_id)
        elif lane_id not in reading:
            reading.add(lane_id)
            threading.Thread(target=read_plate_and_fire, args=(lane_id,), daemon=True).start()

    def cars_view(message=None):
        return {**lot.snapshot(), "message": message}

    def trigger(q):
        lane = q.get("lane", "").upper()
        if lane not in LANE_COLOR:
            return cars_view("lane phải là ENTRY hoặc EXIT")
        return cars_view(fire(lane))

    def background(_q):
        for det in detectors.values():
            det.reset_background()
        return cars_view("Đã chụp lại nền (bỏ tay ra khỏi khung trước khi bấm)")

    preview = None
    if cfg["preview"]["enabled"] and not args.no_preview:
        preview = PreviewServer(cfg["preview"]["port"], actions={
            "/cars": lambda _q: cars_view(), "/trigger": trigger, "/background": background,
        })
        log.info("Preview: http://<ip-pi>:%s", cfg["preview"]["port"])

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    frame_interval = 1 / cfg["camera"]["fps"]
    status_interval = cfg["mqtt"]["status_interval_s"]
    next_status = time.monotonic() + status_interval
    frames = 0
    last_warn = -1e9
    no_signal = np.zeros((480, 640, 3), np.uint8)

    def no_signal_annotated(lot, last_event):
        out = no_signal.copy()
        cv2.putText(out, "KHONG CO HINH TU CAMERA", (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 2)
        cv2.putText(out, "Kiem tra cap CSI / nguon. Van dung duoc nut Thu xe VAO/RA.", (40, 250),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)
        cv2.putText(out, lot.summary(), (40, 330), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 1)
        if last_event:
            cv2.putText(out, last_event, (40, 380), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        return out

    try:
        while running:
            started = time.monotonic()
            frame = camera.read()
            if frame is None:
                # Không có camera / camera treo: vẫn cập nhật trang xem trước, gửi status, phục vụ nút thử.
                if time.monotonic() - last_warn > 30:
                    log.warning("Không nhận được hình từ camera (kiểm tra cáp CSI và nguồn)")
                    last_warn = time.monotonic()
                if preview:
                    preview.update(no_signal, no_signal_annotated(lot, last_event), cfg["preview"]["width"])
                if started >= next_status:
                    publisher.status("DEGRADED")
                    next_status = started + status_interval
                time.sleep(0.5)
                continue

            latest["frame"] = frame
            for lane_id, lane in lanes.items():
                if detectors[lane_id].update(crop(frame, lane["roi"]), started):
                    on_vehicle(lane_id)

            if preview:
                preview.update(frame, annotate(frame, lanes, detectors, lot, last_event, reading),
                               cfg["preview"]["width"])
            if started >= next_status:
                publisher.status()
                next_status = started + status_interval

            frames += 1
            if args.max_frames and frames >= args.max_frames:
                break
            time.sleep(max(0.0, frame_interval - (time.monotonic() - started)))
    finally:
        camera.close()
        publisher.close()


if __name__ == "__main__":
    main()
