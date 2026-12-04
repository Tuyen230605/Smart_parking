"""Vòng lặp pi-01: camera → đọc biển số liên tục ở từng làn → biển được xác nhận → `vehicle_detected`.

Giơ biển số in (hoặc ảnh biển trên điện thoại) vào khung ENTRY = một xe vào, khung EXIT = một xe ra.
Pi chỉ báo khi đọc được một biển hợp lệ, lặp lại đủ số lần với độ tin cậy ≥ 0,85 (plate.py). Không đọc
được biển thì không báo gì. Mọi lượt vẫn chờ quản trị bấm Cho vào/Cho ra trên web.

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

from camera import crop, open_camera, roi_to_pixels
from cars import LotView
from plate import PlateReader, PlateTracker, match_in_lot, normalize_plate, plate_key
from preview import PreviewServer
from publisher import Publisher
from settings import load_config

log = logging.getLogger("pi-vision")
# Backend chỉ nhận ENTRY+GREEN và EXIT+RED (hợp đồng MQTT v1) — giữ nguyên để không phải đổi backend.
LANE_COLOR = {"ENTRY": "GREEN", "EXIT": "RED"}
BOX_COLORS = {"DANG DOC": (200, 200, 200), "THAY BIEN": (255, 120, 0), "DA BAO": (0, 200, 0)}


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default="config.toml")
    p.add_argument("--source", help="ghi đè camera.source (ảnh/video/webcam)")
    p.add_argument("--dry-run", action="store_true", help="không kết nối MQTT, chỉ in message")
    p.add_argument("--no-preview", action="store_true")
    p.add_argument("--max-frames", type=int, default=0, help="dừng sau N frame (dùng khi thử)")
    return p.parse_args()


def annotate(frame, lanes, seen, trackers, lot, last_event):
    """Vẽ khung làn kèm biển vừa đọc: xám = chưa thấy biển, cam = thấy biển, xanh lá = đã báo."""
    out = frame.copy()
    h, w = out.shape[:2]
    thickness = max(2, w // 500)
    scale = w / 1600
    for lane_id, lane in lanes.items():
        plate, score = seen[lane_id]
        if not plate:
            state, label = "DANG DOC", f"{lane_id} dang doc bien..."
        else:
            reported = trackers[lane_id].reported == plate_key(plate)
            state, label = ("DA BAO" if reported else "THAY BIEN"), f"{lane_id} {plate} {score:.0%}"
        p0, p1 = roi_to_pixels(lane["roi"], w, h)
        cv2.rectangle(out, p0, p1, BOX_COLORS[state], thickness)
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
    lot = LotView()
    publisher = Publisher(cfg["device"], cfg["mqtt"], dry_run=args.dry_run, on_lot=lot.update)
    camera = open_camera(cfg["camera"])
    events_lock = threading.Lock()
    last_event = ""
    plate_cfg = {"min_score": 0.85, "window": 3, "need": 2, "clear_reads": 4, "pause_s": 0.05,
                 **cfg.get("plate", {})}
    reader = PlateReader()
    if not reader.available:
        log.error("Không đọc được biển số (thiếu rapidocr): Pi sẽ không báo xe, chỉ dùng được ô nhập biển tay")
    trackers = {lane_id: PlateTracker(plate_cfg["window"], plate_cfg["need"], plate_cfg["min_score"],
                                      plate_cfg["clear_reads"]) for lane_id in lanes}
    seen = {lane_id: (None, 0.0) for lane_id in lanes}   # lần đọc mới nhất của từng làn (để vẽ)
    latest = {"frame": None}                              # frame mới nhất cho luồng đọc biển
    running = True

    def fire(lane_id, plate, confidence):
        """Gửi lượt xe kèm biển. Gọi từ luồng đọc biển hoặc ô nhập biển trên trang preview."""
        nonlocal last_event
        with events_lock:
            publisher.vehicle_detected(lane_id, LANE_COLOR[lane_id], plate, confidence)
            lane = "VAO" if lane_id == "ENTRY" else "RA"
            msg = f"Xe {plate} o lan {lane} ({confidence:.0%}) - cho quan tri cho phep tren web"
            # Log không ghi biển số (dữ liệu cá nhân); biển chỉ hiện trên trang camera và gửi lên đám mây.
            log.info("Báo xe làn %s (độ tin cậy %.2f)", lane_id, confidence)
            last_event = msg
            return msg

    def note(msg):
        nonlocal last_event
        last_event = msg
        return msg

    def handle_plate(lane_id, plate, confidence):
        """Biển đã xác nhận → kiểm với danh sách xe trong bãi rồi báo (hoặc bỏ qua kèm lý do)."""
        s = lot.snapshot()
        if lane_id == "ENTRY":
            if match_in_lot(plate, s["in_lot"] + s["pending_entry"]):
                return note(f"Xe {plate} da trong bai hoac dang cho vao - bo qua")
            return fire(lane_id, plate, confidence)
        matched = match_in_lot(plate, s["in_lot"])   # cho sai 1 ký tự với xe đang đỗ
        if not matched:
            return note(f"Xe {plate} khong co trong bai - bo qua")
        if matched in s["pending_exit"]:
            return note(f"Xe {matched} dang cho ra - bo qua")
        return fire(lane_id, matched, max(confidence, 0.9))

    def scan_lanes():
        """Luồng riêng: OCR lần lượt từng làn trên frame mới nhất (~0,2 s/lần trên Pi 5)."""
        while running:
            frame = latest["frame"]
            if frame is None:
                time.sleep(0.2)
                continue
            for lane_id, lane in lanes.items():
                try:
                    seen[lane_id] = reader.read(crop(frame, lane["roi"]))
                    hit = trackers[lane_id].update(*seen[lane_id])
                    if hit:
                        handle_plate(lane_id, *hit)
                except Exception:  # noqa: BLE001 — một frame lỗi không được dừng việc đọc biển
                    log.exception("Đọc biển làn %s lỗi", lane_id)
            time.sleep(plate_cfg["pause_s"])

    def cars_view(message=None):
        return {**lot.snapshot(), "message": message}

    def trigger(q):
        """Ô nhập biển trên trang camera: dùng khi camera không đọc được (ánh sáng kém, biển mờ)."""
        lane = q.get("lane", "").upper()
        if lane not in LANE_COLOR:
            return cars_view("lane phải là ENTRY hoặc EXIT")
        plate = normalize_plate(q.get("plate"))
        if not plate:
            return cars_view("Biển không hợp lệ (ví dụ 30A-123.45)")
        return cars_view(handle_plate(lane, plate, 1.0))

    preview = None
    if cfg["preview"]["enabled"] and not args.no_preview:
        preview = PreviewServer(cfg["preview"]["port"], actions={"/cars": lambda _q: cars_view(), "/trigger": trigger})
        log.info("Preview: http://<ip-pi>:%s", cfg["preview"]["port"])

    scanner = threading.Thread(target=scan_lanes, daemon=True)
    if reader.available:
        scanner.start()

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
        cv2.putText(out, "Kiem tra cap CSI / nguon. Van nhap bien tay duoc tren trang nay.", (40, 250),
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

            if preview:
                preview.update(frame, annotate(frame, lanes, seen, trackers, lot, last_event),
                               cfg["preview"]["width"])
            if started >= next_status:
                publisher.status()
                next_status = started + status_interval

            frames += 1
            if args.max_frames and frames >= args.max_frames:
                break
            time.sleep(max(0.0, frame_interval - (time.monotonic() - started)))
    finally:
        running = False
        if scanner.is_alive():
            scanner.join(timeout=3)   # để OCR dở dang chạy xong, tránh onnxruntime bị cắt ngang khi thoát
        camera.close()
        publisher.close()


if __name__ == "__main__":
    main()
