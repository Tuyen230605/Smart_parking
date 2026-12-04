"""python -m unittest test_plate  (không cần cài rapidocr: chỉ thử phần chuẩn hóa, bầu chọn, so khớp)"""
import unittest

from plate import match_in_lot, normalize_plate, vote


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


class VoteTest(unittest.TestCase):
    def test_majority_wins_and_disagreement_lowers_confidence(self):
        plate, conf = vote([("30A-123.45", 0.96), ("30A-123.45", 0.94), ("30A-128.45", 0.9), (None, 0.0)])
        self.assertEqual(plate, "30A-123.45")
        self.assertAlmostEqual(conf, 0.95 * 2 / 3, places=3)

    def test_all_agree_keeps_ocr_score(self):
        self.assertEqual(vote([("51K-1234", 0.9), ("51K-1234", 0.94)]), ("51K-1234", 0.92))

    def test_nothing_read(self):
        self.assertEqual(vote([(None, 0.0), (None, 0.0)]), (None, 0.0))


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
