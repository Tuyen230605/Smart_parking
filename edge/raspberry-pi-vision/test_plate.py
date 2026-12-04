"""python -m unittest test_plate  (không cần cài rapidocr: chỉ thử phần chuẩn hóa, xác nhận biển, so khớp)"""
import unittest

from plate import PlateTracker, match_in_lot, normalize_plate


class NormalizeTest(unittest.TestCase):
    def test_common_formats(self):
        self.assertEqual(normalize_plate("30A-123.45"), "30A-123.45")
        self.assertEqual(normalize_plate("51K 1234"), "51K-1234")
        self.assertEqual(normalize_plate("30LD-123.45"), "30LD-123.45")
        self.assertEqual(normalize_plate("30a12345"), "30A-123.45")

    def test_fixes_lookalike_characters_by_position(self):
        self.assertEqual(normalize_plate("3OA-I23.4S"), "30A-123.45")  # chữ ở chỗ số
        self.assertEqual(normalize_plate("308-123.45"), "30B-123.45")  # số ở chỗ seri

    def test_ignores_noise_around_plate(self):
        self.assertEqual(normalize_plate("VN 30A-123.45 ."), "30A-123.45")

    def test_rejects_non_plates(self):
        for raw in ("", "HELLO", "12345", "ABCDEFGH"):
            self.assertIsNone(normalize_plate(raw), raw)


class PlateTrackerTest(unittest.TestCase):
    def test_reports_once_after_two_matching_reads(self):
        t = PlateTracker()
        self.assertIsNone(t.update("30A-123.45", 0.95))
        self.assertEqual(t.update("30A-123.45", 0.91), ("30A-123.45", 0.93))
        self.assertIsNone(t.update("30A-123.45", 0.93))  # vẫn biển đó trong làn: không báo lại

    def test_low_score_or_disagreement_does_not_report(self):
        t = PlateTracker()
        self.assertIsNone(t.update("30A-123.45", 0.7))
        self.assertIsNone(t.update("30A-123.45", 0.75))
        t = PlateTracker()
        self.assertIsNone(t.update("30A-123.45", 0.95))
        self.assertIsNone(t.update("30A-128.45", 0.95))

    def test_same_plate_again_after_lane_clears(self):
        t = PlateTracker(clear_reads=2)
        t.update("51K-1234", 0.9)
        self.assertIsNotNone(t.update("51K-1234", 0.9))
        t.update(None, 0.0)
        t.update(None, 0.0)
        t.update("51K-1234", 0.9)
        self.assertIsNotNone(t.update("51K-1234", 0.9))

    def test_nothing_read_never_reports(self):
        t = PlateTracker()
        for _ in range(5):
            self.assertIsNone(t.update(None, 0.0))


class MatchInLotTest(unittest.TestCase):
    LOT = ["30A-123.45", "51K-678.90", "11111"]

    def test_exact_and_one_char_off(self):
        self.assertEqual(match_in_lot("30A-123.45", self.LOT), "30A-123.45")
        self.assertEqual(match_in_lot("30A-128.45", self.LOT), "30A-123.45")

    def test_unknown_plate(self):
        self.assertIsNone(match_in_lot("29C-555.55", self.LOT))
        self.assertIsNone(match_in_lot(None, self.LOT))


if __name__ == "__main__":
    unittest.main()
