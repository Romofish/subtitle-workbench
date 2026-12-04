"""Prepare local Subtitle Edit 5.3 plugins and their shortcut-import file."""

import argparse
import json
from pathlib import Path
import shutil


PROFILES = (
    ("ActorLena", "角色 Lena", "D1", "Lena", None, None),
    ("ActorMiu", "角色 Miu", "D2", "Miu", None, None),
    ("ActorStaff", "角色 工作人员", "D3", "工作人员", None, None),
    ("ActorOffscreen", "角色 画外音", "D4", "画外音", None, None),
    ("ActorHost", "角色 主持人", "D5", "主持人", None, None),
    ("StyleLena", "Lena 角色和样式", "Q", "Lena", "Lena", "&H00FFC7E7"),
    ("StyleMiu", "Miu 角色和样式", "W", "Miu", "Miu", "&H009DE0FF"),
    ("StyleWhite", "其他人员白字", "E", "其他人员", "白字", "&H00FFFFFF"),
    ("StylePink", "粉丝评论粉色", "R", "粉丝", "直播评论", "&H00BB8FFF"),
)


def write_json(target, value):
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare(binaries, stage, settings):
    stage.mkdir(parents=True, exist_ok=True)
    shortcuts = list(settings["Shortcuts"])
    slots = list(settings.get("CustomShortcuts") or [])
    slots.extend({"Name": "", "ActiveIn": "General", "Steps": []} for _ in range(8 - len(slots)))
    if any(slot.get("Steps") for slot in slots):
        raise ValueError("SE 已有自定义快捷键，需保全当前配置。")
    keys = {key for _, _, key, *_ in PROFILES}
    if any(len(row["Keys"]) == 1 and row["Keys"][0] in keys for row in shortcuts):
        raise ValueError("至少一个目标按键已有绑定。")

    slot_index = 0
    for command, label, key, actor, style, color in PROFILES:
        plugin_name = "Workbench " + command
        action = "Plugin_Workbench_" + command
        if key == "D5":
            shortcuts.append({"ActionName": action, "Keys": [key], "ControlName": "General"})
        else:
            slots[slot_index] = {
                "Name": label,
                "Steps": [{"Type": "RunCommand", "ActionName": action}],
                "ActiveIn": "SubtitleGrid",
            }
            slot_index += 1
            shortcuts.append({
                "ActionName": f"CustomShortcut{slot_index}Command",
                "Keys": [key],
                "ControlName": "SubtitleGrid",
            })
        folder = stage / "Plugins" / ("Workbench-" + command)
        folder.mkdir(parents=True, exist_ok=True)
        for file in ("SubtitleEditRoles.dll", "SubtitleEditRoles.deps.json", "SubtitleEditRoles.runtimeconfig.json"):
            shutil.copyfile(binaries / file, folder / file)
        write_json(folder / "plugin.json", {
            "apiVersion": 1,
            "name": plugin_name,
            "description": label,
            "version": "1.0.0",
            "minSeVersion": "5.3.0",
            "runtime": "dotnet",
            "entry": "SubtitleEditRoles.dll",
        })
        write_json(folder / "role.json", {"label": label, "actor": actor, "style": style, "color": color})

    # Built-in settings import supports choosing only the Shortcuts section.
    existing_slots = {
        name: value for name, value in settings.items()
        if name.startswith(("Color", "Surround", "CustomSearch", "VideoMoveCustom"))
        or name == "ShortcutsMigrationVersion"
    }
    write_json(stage / "shortcut-settings.json", {
        "exportSourceOs": "Windows",
        "exportIncludesShortcutSlots": True,
        "General": None,
        "Appearance": None,
        "AutoTranslate": None,
        "Waveform": None,
        **existing_slots,
        "Shortcuts": shortcuts,
        "CustomShortcuts": slots,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", type=Path)
    parser.add_argument("stage", type=Path)
    parser.add_argument("settings", type=Path)
    args = parser.parse_args()
    prepare(args.binaries, args.stage, json.loads(args.settings.read_text(encoding="utf-8-sig")))
