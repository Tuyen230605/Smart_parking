"""Đọc biển số ô tô trong khung làn: OCR (RapidOCR) → chuẩn hóa theo mẫu biển VN → xác nhận qua nhiều lần đọc.

Biển ô tô VN: 2 số tỉnh + seri 1–2 chữ + 4–5 số, ví dụ 30A-123.45, 51K-1234, 30LD-123.45.
OCR hay nhầm các ký tự giống nhau (0/D, 8/B, 5/S…), nên sửa theo vị trí: chỗ phải là số thì đổi chữ → số,
chỗ seri thì đổi số → chữ. Kết quả nào phải sửa ít ký tự nhất được ưu tiên.

Ảnh chỉ xử lý trong bộ nhớ; chỉ chuỗi biển số và độ tin cậy được gửi lên đám mây.
"""
import logging
import re
from collections import deque

import numpy as np

log = logging.getLogger(__name__)

SERIES_LETTERS = set("ABCDEFGHKLMNPSTUVXYZ")  # biển VN không dùng I, J, O, Q, R, W
TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "U": "0", "I": "1", "L": "1", "J": "1", "Z": "2", "S": "5",
            "G": "6", "T": "7", "B": "8", "A": "4"}
TO_LETTER = {"0": "D", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
# (độ dài chuỗi, số chữ seri): 9 = 30LD12345, 8 = 30A12345 hoặc 30LD1234, 7 = 30A1234
LAYOUTS = ((9, 2), (8, 1), (8, 2), (7, 1))


def plate_key(text):
    """Khóa so khớp giống backend: chỉ chữ/số in hoa ('30a-123.45' → '30A12345')."""
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper()) or None


def _fix(chars, mapping, ok):
    """Sửa từng ký tự theo mapping; trả (chuỗi, số ký tự phải sửa) hoặc None nếu có ký tự không cứu được."""
    out, fixes = [], 0
    for c in chars:
        if not ok(c):
            c, fixes = mapping.get(c), fixes + 1
            if c is None:
                return None
        out.append(c)
    return "".join(out), fixes


def _parse(window, n_series):
    province = _fix(window[:2], TO_DIGIT, str.isdigit)
    series = _fix(window[2:2 + n_series], TO_LETTER, SERIES_LETTERS.__contains__)
    number = _fix(window[2 + n_series:], TO_DIGIT, str.isdigit)
    if not (province and series and number):
        return None
    num = number[0]
    text = f"{province[0]}{series[0]}-" + (f"{num[:3]}.{num[3:]}" if len(num) == 5 else num)
    return text, province[1] + series[1] + number[1]


def normalize_plate(raw):
    """Tìm biển ô tô hợp lệ trong chuỗi OCR; trả dạng hiển thị '30A-123.45' hoặc None."""
    s = plate_key(raw) or ""
    # Chi phí = ký tự phải sửa + ký tự bỏ ra ngoài; bằng nhau thì lấy chuỗi dài hơn
    # (để "3OA-I23.4S" thành 30A-123.45 chứ không cắt còn 30A-1234).
    best = None  # (chi phí, -độ dài, vị trí, biển)
    for length, n_series in LAYOUTS:
        for i in range(len(s) - length + 1):
            parsed = _parse(s[i:i + length], n_series)
            if parsed:
                cand = (parsed[1] + len(s) - length, -length, i, parsed[0])
                best = min(best, cand) if best else cand
    return best[3] if best else None


class PlateTracker:
    """Theo dõi các lần đọc của MỘT làn; xác nhận một biển khi nó lặp lại đủ nhiều lần gần đây.

    Báo mỗi biển đúng một lần. Muốn báo lại (cùng biển hay biển khác) thì làn phải trống `clear_reads`
    lần đọc liên tiếp, hoặc một biển khác được xác nhận.
    """

    def __init__(self, window=3, need=2, min_score=0.85, clear_reads=4):
        self.history = deque(maxlen=window)
        self.need, self.min_score, self.clear_reads = need, min_score, clear_reads
        self.reported = None   # khóa biển đã báo, chờ làn trống
        self.empty = 0

    def update(self, plate, score):
        """Đưa một lần đọc vào; trả (biển, độ tin cậy) khi xác nhận biển mới, còn lại None."""
        self.history.append((plate, score))
        if not plate:
            self.empty += 1
            if self.empty >= self.clear_reads:
                self.reported = None
            return None
        self.empty = 0
        key = plate_key(plate)
        same = [(p, s) for p, s in self.history if p and plate_key(p) == key]
        confidence = round(float(np.mean([s for _, s in same])), 3)
        if len(same) < self.need or confidence < self.min_score or key == self.reported:
            return None
        self.reported = key
        return plate, confidence


def _distance(a, b):
    """Số ký tự khác nhau tối thiểu (Levenshtein) giữa hai chuỗi ngắn."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def match_in_lot(plate, in_lot):
    """Ở làn RA: tìm xe trong bãi khớp biển đọc được (cho sai 1 ký tự). Trả biển trong bãi hoặc None."""
    key = plate_key(plate)
    if not key:
        return None
    cars = {plate_key(p): p for p in in_lot if plate_key(p)}
    if key in cars:
        return cars[key]
    near = [p for k, p in cars.items() if _distance(key, k) <= 1]
    return near[0] if len(near) == 1 else None


class PlateReader:
    """Bọc RapidOCR 3.x (model PP-OCR chạy bằng onnxruntime trên CPU). Không cài được thì available = False.

    Đo trên Pi 5 với ảnh làn 648×972: mặc định ~700 ms/lần, phần lớn ở bước tìm vùng chữ. Giới hạn ảnh vào
    bước đó còn 480 px và bỏ bước xoay chữ (biển giơ thẳng) → ~200 ms/lần, vẫn đọc đúng biển nhỏ.
    """

    DET_SIDE = 480

    def __init__(self):
        self.engine = None
        try:
            from rapidocr import RapidOCR
        except ImportError:
            log.warning("Chưa cài rapidocr: không đọc biển số, đám mây sẽ cấp biển demo")
            return
        self.engine = RapidOCR(params={"Det.limit_side_len": self.DET_SIDE, "Det.limit_type": "max"})
        # RapidOCR cảnh báo mỗi khi ảnh không có chữ (phần lớn thời gian, vì đọc liên tục) → chỉ giữ lỗi thật.
        # Logger của nó tự đặt mức khi import, nên phải chỉnh sau khi tạo engine.
        logging.getLogger("RapidOCR").setLevel(logging.ERROR)

    @property
    def available(self):
        return self.engine is not None

    def read(self, img):
        """Đọc một ảnh làn; trả (biển|None, điểm OCR)."""
        if self.engine is None or img is None or img.size == 0:
            return None, 0.0
        out = self.engine(img, use_cls=False)
        if out.boxes is None or out.txts is None:
            return None, 0.0
        # Mỗi dòng chữ: (tâm y, x trái, chữ, điểm). Sắp từ trên xuống để ghép được biển hai dòng.
        lines = sorted((float(np.mean(b[:, 1])), float(np.min(b[:, 0])), t, float(s))
                       for b, t, s in zip(np.asarray(out.boxes), out.txts, out.scores))
        candidates = [([ln], ln[2]) for ln in lines]
        candidates += [([a, b], a[2] + b[2]) for a, b in zip(lines, lines[1:])]
        best = (None, 0.0)
        for used, text in candidates:
            plate = normalize_plate(text)
            score = float(np.mean([ln[3] for ln in used]))
            if plate and score > best[1]:
                best = (plate, round(score, 3))
        return best
