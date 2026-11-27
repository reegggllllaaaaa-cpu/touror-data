"""時段管制正規化（roadnet/timed_access.py）：值都取自 2026-11 台灣 OSM 實際出現的寫法。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "roadnet"))
import timed_access as T  # noqa: E402


class NormalizeTest(unittest.TestCase):
    def n(self, v):
        return T.normalize_value(v)[0]

    def test_displacement_dropped(self):
        # 排氣量不是時間條件：整段移除，牌照分級交給 App
        self.assertIsNone(self.n("yes @ (displacement >= 250 cc)"))
        self.assertIsNone(self.n("no @ <=250 cc"))
        self.assertIsNone(self.n("no @ (displacement <= 149 cc)"))
        self.assertIsNone(self.n("no @ 10t"))
        self.assertIsNone(self.n("no @ (weight>6.5 AND 07:00-20:00)"))

    def test_spaces_and_padding(self):
        self.assertEqual(self.n("no @ (Mo-Fr 18:00-23:00; Sa-Su 11:00-23: 00)"), "no @ (Mo-Fr 18:00-23:00; Sa-Su 11:00-23:00)")
        self.assertEqual(self.n("No @ (Mo - Fr 07:00 - 09:00)"), "no @ (Mo-Fr 07:00-09:00)")
        self.assertEqual(self.n("yes @ 7:10-8:10"), "yes @ (07:10-08:10)")
        self.assertEqual(self.n("no@16:00-24:00"), "no @ (16:00-23:59)")
        self.assertEqual(self.n("no @ Mo-Su 00:00-48:00"), "no @ (Mo-Su 00:00-23:59)")

    def test_comma_lists_split(self):
        self.assertEqual(self.n("no @ (Mo-Fr 07:15-07:45,12:00-12:30)"), "no @ (Mo-Fr 07:15-07:45; Mo-Fr 12:00-12:30)")
        self.assertEqual(self.n("no @ Mo-Fr 07:30-09:00; no @ Mo-Fr 11:30-13:00"), "no @ (Mo-Fr 07:30-09:00; Mo-Fr 11:30-13:00)")
        self.assertEqual(self.n("yes @ (Sa,Su 13:00-19:00)"), "yes @ (Sa 13:00-19:00; Su 13:00-19:00)")

    def test_holidays_conservative(self):
        # 禁止類：PH off 刪掉（假日也管制），PH 時段改成每天
        self.assertEqual(self.n("no@(Mo-Fr 07:00-09:00; PH off)"), "no @ (Mo-Fr 07:00-09:00)")
        self.assertEqual(self.n("no@(17:30-19:30, PH off)"), "no @ (17:30-19:30)")
        self.assertEqual(self.n("no @ (Mo-Fr 18:00-23:00; PH 11:00-23:00)"), "no @ (Mo-Fr 18:00-23:00; Mo-Su 11:00-23:00)")
        # 允許類：PH 從星期清單拿掉（假日不放行）
        self.assertEqual(self.n("yes @ (Sa-Su,PH 12:00-22:00)"), "yes @ (Sa-Su 12:00-22:00)")
        self.assertEqual(self.n("No @ (Mo - Fr 07:00 - 09:00);Yes @ (PH)"), "no @ (Mo-Fr 07:00-09:00)")

    def test_date_range_kept(self):
        v = "no @ (2026 Oct 05-2026 Dec 11)"
        self.assertEqual(T.normalize_value(v), (v, ["含日期區間，維持原值"], "keep"))

    def test_fix_tags(self):
        tags = {"highway": "primary", "motorcycle:conditional": "yes @ (displacement >= 250 cc)", "name": "x"}
        nt, ch = T.fix_tags(tags)
        self.assertNotIn("motorcycle:conditional", nt)
        self.assertEqual(nt["touror:orig_motorcycle:conditional"], "yes @ (displacement >= 250 cc)")
        self.assertEqual(nt["touror:cond_fix"], "yes")
        self.assertEqual(len(ch), 1)
        ok = {"highway": "primary", "motor_vehicle:conditional": "no @ (Mo-Fr 17:20-19:30)"}
        self.assertEqual(T.fix_tags(ok), (ok, []))

    def test_displacement_ban(self):
        base = {"highway": "primary", "motorcycle": "no", "oneway": "yes", "motorcycle:conditional": "yes @ (displacement >= 250 cc)"}
        self.assertEqual(T.displacement_ban(base), ("forward", 250))
        self.assertEqual(T.displacement_ban(dict(base, oneway="-1")), ("backward", 250))
        self.assertEqual(T.displacement_ban({k: v for k, v in base.items() if k != "oneway"}), ("both", 250))
        self.assertEqual(T.displacement_ban(dict(base, **{"motorcycle:conditional": "yes @ (displacement>250cc)"})), ("forward", 251))
        # 同義寫法：motorcycle 未標／yes／designated＋no @ (<=250) 或 yes @ (>=250) → 白牌禁、進走廊
        syn = {"highway": "trunk_link", "oneway": "yes", "motorcycle:conditional": "no @ (displacement <= 250 cc)"}
        self.assertEqual(T.displacement_ban(syn), ("forward", 251))
        self.assertEqual(T.displacement_ban(dict(syn, **{"motorcycle:conditional": "no @ (displacement<251cc)"})), ("forward", 251))
        self.assertEqual(T.displacement_ban(dict(syn, **{"motorcycle:conditional": "no @ <=250 cc"})), ("forward", 251))
        self.assertEqual(T.displacement_ban(dict(syn, motorcycle="yes")), ("forward", 251))
        self.assertEqual(T.displacement_ban(dict(base, motorcycle="yes")), ("forward", 250))
        self.assertEqual(T.displacement_ban(dict(base, motorcycle="designated", oneway="no")), ("both", 250))
        # 只放紅牌、小排氣量門檻、混時間條件、motorcycle=no＋no @、非道路：不處理
        self.assertIsNone(T.displacement_ban(dict(base, **{"motorcycle:conditional": "yes @ (displacement >= 550 cc)"})))
        self.assertIsNone(T.displacement_ban(dict(syn, motorcycle="yes", **{"motorcycle:conditional": "no @ (displacement <= 149 cc)"})))
        self.assertIsNone(T.displacement_ban(dict(base, **{"motorcycle:conditional": "yes @ (displacement >= 250 cc); no @ (Mo-Fr 07:00-09:00)"})))
        self.assertIsNone(T.displacement_ban(dict(syn, motorcycle="no")))
        self.assertIsNone(T.displacement_ban(dict(syn, motorcycle="private")))
        self.assertIsNone(T.displacement_ban({k: v for k, v in base.items() if k != "highway"}))

    def test_plate_corridor_flag(self):
        self.assertFalse(T.plate_corridor_enabled({}))
        self.assertFalse(T.plate_corridor_enabled({"PLATE_CORRIDOR_FROM_OSM": "0"}))
        self.assertTrue(T.plate_corridor_enabled({"PLATE_CORRIDOR_FROM_OSM": "1"}))
        cases = [
            {"highway": "trunk", "motorcycle": "no", "oneway": "yes", "motorcycle:conditional": "yes @ (displacement >= 250 cc)"},
            {"highway": "trunk_link", "oneway": "yes", "motorcycle:conditional": "no @ (displacement <= 250 cc)"},
            {"highway": "primary", "motorcycle": "yes", "motorcycle:conditional": "yes @ (displacement>=250cc)"},
        ]
        for orig in cases:
            db = T.displacement_ban(orig)
            self.assertIsNotNone(db)
            fixed, _ = T.fix_tags(orig)
            # 旗標關：motorcycle 與 motorcycle:conditional 與原始完全相同（= main 行為），不標走廊
            off = T.plate_corridor_tags(orig, fixed, db[0], False)
            self.assertEqual(off, orig)
            self.assertEqual(off.get("motorcycle"), orig.get("motorcycle"))
            self.assertNotIn("touror:moto_ban", off)
            # 旗標開：進走廊；原本 motorcycle=no 才從 tiles 拿掉
            on = T.plate_corridor_tags(orig, fixed, db[0], True)
            self.assertEqual(on["touror:moto_ban"], "white_green:" + db[0])
            if orig.get("motorcycle") == "no":
                self.assertNotIn("motorcycle", on); self.assertEqual(on["touror:orig_motorcycle"], "no")
            else:
                self.assertEqual(on.get("motorcycle"), orig.get("motorcycle"))

    def test_reminder_entry(self):
        orig = {"highway": "trunk_link", "name": "基隆路入口匝道", "motor_vehicle:conditional": "no @ Mo-Fr 17:20-19:30"}
        nt, _ = T.fix_tags(orig)
        pts = [(25.0131, 121.5395), (25.01271, 121.53904), (25.0123, 121.5386)]
        e = T.reminder_entry(229193788, nt, orig, pts)
        self.assertEqual(e["rules"][0]["normalized"], "no @ (Mo-Fr 17:20-19:30)")
        self.assertEqual(e["rules"][0]["original"], "no @ Mo-Fr 17:20-19:30")
        self.assertTrue(e["rules"][0]["affects_motorcycle_routing"])
        self.assertEqual(e["line"][0], [121.5395, 25.0131])
        self.assertIsNone(T.reminder_entry(1, {"highway": "primary"}, {}, pts))


if __name__ == "__main__":
    unittest.main()
