"""Generate SYNTHETIC screenshot fixtures (test odds only, not real market data).

python tests/fixtures/make_ocr_fixtures.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
FONT = Path("C:/Windows/Fonts/msyh.ttc")


def font(size):
    return ImageFont.truetype(str(FONT), size) if FONT.exists() else ImageFont.load_default()


def crown():
    img = Image.new("RGB", (900, 360), "white")
    d = ImageDraw.Draw(img)
    f, fb = font(26), font(28)
    d.text((20, 15), "皇冠 足球 今日赛事 (测试数据)", fill="black", font=fb)
    rows = [
        ("测试联赛", "主队甲  vs  客队乙", "受半球", "0.95", "平/半", "0.88", "大 2.5", "0.90"),
        ("测试联赛", "主队丙  vs  客队丁", "-0.5", "1.02", "0/0.5", "0.84", "小 3", "0.97"),
        ("测试联赛", "主队戊  vs  客队己", "+1.5", "0.91", "半/一", "0.99", "", ""),
    ]
    y = 80
    for r in rows:
        x = 20
        for i, cell in enumerate(r):
            d.text((x, y), cell, fill="black", font=f)
            x += [120, 260, 100, 80, 90, 80, 90, 80][i]
        y += 80
    return img


def jc():
    img = Image.new("RGB", (760, 300), "white")
    d = ImageDraw.Draw(img)
    f, fb = font(26), font(28)
    d.text((20, 15), "竞彩足球 胜平负 (测试数据)", fill="black", font=fb)
    rows = [("周四001", "主队甲 VS 客队乙", "胜 1.80", "平 3.40", "负 4.10"),
            ("周四002", "主队丙 VS 客队丁", "胜 3.35", "平 3.20", "负 2.05")]
    y = 90
    for r in rows:
        x = 20
        for i, cell in enumerate(r):
            d.text((x, y), cell, fill="black", font=f)
            x += [120, 250, 120, 120, 120][i]
        y += 90
    return img


if __name__ == "__main__":
    crown().save(HERE / "crown_synthetic.png")
    jc().save(HERE / "jc_synthetic.png")
    print("written", list(HERE.glob("*.png")))
