"""将已确认的浏览器小院素材转为固件数组；不连接或操作设备。"""
from pathlib import Path
import json
import logging

ROOT = Path(__file__).resolve().parents[1]


def c_array(name: str, values: list[int]) -> str:
    """将名称和字节列表转换为 C 数组文本；返回 str，无预期异常。"""
    rows = [", ".join(f"0x{v:02x}" for v in values[i:i + 24]) for i in range(0, len(values), 24)]
    return f"static const uint8_t {name}[] PROGMEM = {{\n" + ",\n".join(rows) + "\n};\n"


def main() -> None:
    """校验素材并生成背景、28 帧及透明掩码；无返回值，文件或尺寸错误时抛出异常。"""
    logging.basicConfig(filename=ROOT / "logs/prepare-goose-assets.log", level=logging.INFO)
    data = json.loads((ROOT / "design/assets/goose-garden-assets.json").read_text())
    assert (data["width"], data["height"]) == (400, 300)
    assert len(data["background"]) == 15000 and len(data["frames"]) == 28
    # 回归实物出现的细线丢失：这些连续结构在背景中必须存在，不能只有文字通过。
    # 直接检查最终设备位图，而不是仅检查浏览器预览或文件长度。
    def has_ink(x: int, y: int) -> bool:
        """检查背景坐标是否有黑色墨迹；返回 bool，坐标越界会抛 IndexError。"""
        return bool(data["background"][y * 50 + x // 8] & (1 << (x % 8)))

    strokes = {
        "header_divider": [(x, 58) for x in range(18, 383)],
        "house_wall": [(35, y) for y in range(114, 167)],
        "tree_trunk": [(329, y) for y in range(132, 163)],
        "speech_border": [(x, 81) for x in range(149, 283)],
    }
    for name, points in strokes.items():
        count = sum(has_ink(x, y) for x, y in points)
        assert count >= len(points) * 0.9, f"Missing visible stroke: {name} {count}/{len(points)}"
        logging.info("Stroke verified: %s %d/%d", name, count, len(points))
    # 标签原位置应为空白，防止浏览器缓存把旧版“示例计划”重新带进固件。
    label_ink = sum(has_ink(x, y) for y in range(229, 248) for x in range(330, 385))
    assert label_ink == 0, f"Removed label area is not blank: {label_ink} pixels"
    logging.info("Removed label verified: zero ink pixels in former label area")
    out = "// Generated from approved browser preview.\n#pragma once\n#include <Arduino.h>\n"
    out += c_array("garden_background", data["background"])
    for index, frame in enumerate(data["frames"]):
        assert len(frame["bits"]) == len(frame["mask"]) == 14 * 117
        assert all((bit & ~mask) == 0 for bit, mask in zip(frame["bits"], frame["mask"]))
        out += c_array(f"goose_bits_{index}", frame["bits"])
        out += c_array(f"goose_mask_{index}", frame["mask"])
    for kind in ["bits", "mask"]:
        out += f"static const uint8_t *const goose_{kind}[] = {{" + ",".join(f"goose_{kind}_{i}" for i in range(28)) + "};\n"
    (ROOT / "firmware/goose_garden/garden_assets.h").write_text(out)
    logging.info("READY: 400x300 garden, 28 frames, 108x117 each, transparency masks validated")


if __name__ == "__main__":
    main()
